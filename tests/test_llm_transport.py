from __future__ import annotations

import io
import json
import ssl
import urllib.error
import urllib.request

import pytest

from src.backend import llm_transport


class _SSEStream:
    def __init__(self, raw: bytes):
        self.headers = {"Content-Type": "text/event-stream"}
        self.fp = type("FP", (), {"raw": type("Raw", (), {"_sock": type("Sock", (), {
            "settimeout": lambda *_: None, "fileno": lambda self: -1})()})()})()
        self._raw = io.BytesIO(raw)
    def __enter__(self): return self
    def __exit__(self, *_args): return False
    def read1(self, size): return self._raw.read(size)


class _TimeoutSSEStream(_SSEStream):
    def __init__(self, error: BaseException = TimeoutError("socket stalled")):
        super().__init__(b'data: {"choices":[{"delta":{"content":"partial"}}]}\\n\\n')
        self.error = error
        self.read_calls = 0
        self.closed = False

    def read1(self, size):
        self.read_calls += 1
        if self.read_calls == 1:
            return super().read1(size)
        raise self.error

    def close(self):
        self.closed = True


def test_http_error_includes_redacted_body_excerpt():
    error = llm_transport.LLMHTTPError(403, '{"message":"blocked Bearer secret-token"}')
    assert "HTTP 403" in str(error)
    assert "blocked" in str(error)
    assert "secret-token" not in str(error)
    assert "Bearer [redacted]" in str(error)


def test_json_and_sse_requests_include_user_agent(monkeypatch):
    seen = []

    class Response:
        status = 200
        headers = {"Content-Type": "application/json"}
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self): return b'{"choices":[{"message":{"content":"ok"},"finish_reason":"stop"}]}'

    def open_request(request, **_kwargs):
        seen.append(request.get_header("User-agent"))
        if len(seen) == 2:
            raise urllib.error.HTTPError("https://example", 403, "blocked", {}, io.BytesIO(b"blocked"))
        return Response()

    monkeypatch.setattr(llm_transport, "_open_request", open_request)
    json_result = llm_transport.request_json("https://example/v1", {}, {}, retries=0)
    assert json_result["choices"][0]["message"]["content"] == "ok"
    with pytest.raises(llm_transport.LLMHTTPError):
        llm_transport.request_text(
            "https://example/v1/chat/completions", {"model": "m"}, {},
            protocol="openai_chat_completions", retries=0,
        )
    assert len(seen) == 2
    assert all(value and value.startswith("Mozilla/5.0") for value in seen)


def test_high_effort_timeout_default_is_600_seconds():
    from src.backend.audio_generation_service import effective_llm_timeouts

    assert effective_llm_timeouts({}, effort="high") == (20, 600)
    assert effective_llm_timeouts({"read_timeout": 420}, effort="high") == (20, 420)


def test_https_handler_uses_ssl_context_and_split_timeouts(monkeypatch):
    seen = {}

    class FakeSocket:
        def settimeout(self, value):
            seen["read_timeout"] = value

    captured = {}

    class FakeOpener:
        def open(self, request, timeout):
            captured["timeout"] = timeout
            return object()

    def build_opener(*handlers):
        captured["handlers"] = handlers
        return FakeOpener()

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    request = urllib.request.Request("https://example.test/v1", data=b"{}", method="POST")
    result = llm_transport._open_request(request, connect_timeout=20, read_timeout=31)
    assert result is not None
    assert captured["timeout"] == 31
    https_handler = next(handler for handler in captured["handlers"] if isinstance(handler, urllib.request.HTTPSHandler))

    def do_open(connection_class, req, **kwargs):
        captured.update(connection_class=connection_class, request=req, connection_kwargs=kwargs)
        return "opened"

    https_handler.do_open = do_open
    assert https_handler.https_open(request) == "opened"
    assert isinstance(captured["connection_kwargs"]["context"], ssl.SSLContext)

    def base_connect(connection):
        connection.sock = FakeSocket()

    monkeypatch.setattr(llm_transport.http.client.HTTPSConnection, "connect", base_connect)
    connection_class = captured["connection_class"]
    connection = connection_class("example.test", timeout=20, context=captured["connection_kwargs"]["context"])
    connection.connect()
    assert connection.timeout == 20
    assert seen["read_timeout"] == 31


def test_sse_read_timeout_closes_response_and_reports_read_timeout(monkeypatch):
    response = _TimeoutSSEStream()
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    with pytest.raises(llm_transport.LLMReadTimeout) as exc_info:
        llm_transport.request_text("https://example/v1/chat/completions", {"model": "m"}, {}, retries=0)
    assert response.closed is True
    assert response.read_calls == 2
    assert "read timeout" in str(exc_info.value)


def test_sse_buffered_reader_error_is_converted_without_second_read(monkeypatch):
    response = _TimeoutSSEStream(OSError("cannot read from timed out object"))
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    with pytest.raises(llm_transport.LLMReadTimeout) as exc_info:
        llm_transport.request_text("https://example/v1/chat/completions", {"model": "m"}, {}, retries=0)
    assert response.closed is True
    assert response.read_calls == 2
    assert "read timeout" in str(exc_info.value)


def test_generation_reports_read_timeout_context_and_stops(monkeypatch, tmp_path):
    from src.backend import audio_generation_service

    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "mock-secret")

    def timeout_request(_url, _payload, _headers, **kwargs):
        kwargs["on_delta"]("partial", 7)
        raise llm_transport.LLMReadTimeout(2.5, received=31)

    monkeypatch.setattr(audio_generation_service, "_transport_request_text", timeout_request)
    config = {
        "provider": {
            "vendor": "custom_gateway",
            "base_url": "https://gateway.example/v1",
            "auth": {"secret_ref": "env:UNIT_TEST"},
        },
        "model": "deepseek-v4.1-flash-1017",
        "llm_settings": {"effort": "high", "stream": True},
    }
    with pytest.raises(RuntimeError) as exc_info:
        audio_generation_service.generate_audio_preview(
            config, {"_step": "script", "effort": "high"},
            tts_config={"mode": "gtts"}, output_dir=tmp_path,
        )
    message = str(exc_info.value)
    assert "read timeout" in message
    assert "bước con 'Viết chương'" in message
    assert "model=deepseek-v4.1-flash-1017" in message
    assert "effort=high" in message
    assert "đã nhận 7 ký tự/chunk" in message
    assert "cannot read from timed out object" not in message


def test_request_text_sse_decodes_deltas_and_reports_progress(monkeypatch):
    seen = []
    response = _SSEStream(
        b'data: {"choices":[{"delta":{"content":"xin "}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":"chao"}}]}\n\n'
        b'data: [DONE]\n\n')
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    text, streamed = llm_transport.request_text("https://example/v1/chat/completions", {"model": "m"}, {},
        on_delta=lambda delta, count: seen.append((delta, count)), retries=0)
    assert (text, streamed) == ("xin chao", True)
    assert seen == [("xin ", 4), ("chao", 8)]


def test_sse_utf8_chunk_boundaries_and_chapters_json_round_trip(monkeypatch, tmp_path):
    from src.backend.api_config_service import _atomic_write_json

    text = 'Nam tắt camera. “Không mở,” cô nói.'
    payload = ('data: ' + json.dumps({"choices": [{"delta": {"content": text}}]}, ensure_ascii=False)
              + '\n\n' + 'data: [DONE]\n\n').encode("utf-8")

    class FragmentedStream(_SSEStream):
        def read1(self, size):
            # Split multibyte Vietnamese/curly-quote characters across reads.
            return self._raw.read(min(size, 1))

    response = FragmentedStream(payload)
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    result, streamed = llm_transport.request_text(
        "https://example/v1/chat/completions", {"model": "m"}, {}, retries=0)
    assert streamed is True
    assert result == text

    target = tmp_path / "chapters.json"
    expected = {"chapters": [{"chapter_index": 2, "script_text": result}]}
    _atomic_write_json(target, expected)
    assert json.loads(target.read_text(encoding="utf-8")) == expected


def test_request_text_falls_back_to_json_when_sse_not_supported(monkeypatch):
    calls = []
    def open_request(request, **_kwargs):
        calls.append(request)
        raise urllib.error.HTTPError(request.full_url, 404, "unsupported", {}, io.BytesIO(b""))
    monkeypatch.setattr(llm_transport, "_open_request", open_request)
    monkeypatch.setattr(llm_transport, "request_json", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": "fallback"}}]})
    assert llm_transport.request_text("https://example/v1/chat/completions", {"model": "m"}, {}, retries=0) == ("fallback", False)
    assert len(calls) == 1


def test_gemini_stream_fallback_uses_non_stream_generate_endpoint(monkeypatch):
    calls = []
    def open_request(request, **_kwargs):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 404, "unsupported", {}, io.BytesIO(b""))
    monkeypatch.setattr(llm_transport, "_open_request", open_request)
    monkeypatch.setattr(llm_transport, "request_json", lambda url, *_args, **_kwargs: calls.append(url) or {
        "candidates": [{"content": {"parts": [{"text": "fallback"}]}}]})
    result = llm_transport.request_text("https://example/v1/models/m:streamGenerateContent?alt=sse",
        {"contents": []}, {}, protocol="gemini", retries=0)
    assert result == ("fallback", False)
    assert calls[-1] == "https://example/v1/models/m:generateContent"


def test_read_timeout_never_retries_after_headers(monkeypatch):
    calls = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): return False
    def open_request(*_args, **_kwargs):
        calls.append(1)
        return Response()
    monkeypatch.setattr(llm_transport, "_open_request", open_request)
    monkeypatch.setattr(llm_transport, "read_response", lambda *_args, **_kwargs: (_ for _ in ()).throw(llm_transport.LLMReadTimeout()))
    with pytest.raises(llm_transport.LLMReadTimeout):
        llm_transport.request_json("https://example/v1", {}, {}, retries=1)
    assert len(calls) == 1


def test_sse_stream_without_terminal_event_fails_instead_of_returning_partial_text(monkeypatch):
    response = _SSEStream(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    with pytest.raises(llm_transport.LLMStreamIncomplete):
        llm_transport.request_text("https://example/v1/chat/completions", {"model": "m"}, {}, retries=0)


def test_connect_timeout_retries_once(monkeypatch):
    calls = []
    def open_request(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise llm_transport.LLMConnectTimeout()
        return type("Response", (), {"__enter__": lambda self: self, "__exit__": lambda *_: False,
                                      "read": lambda self: b'{"ok":true}'})()
    monkeypatch.setattr(llm_transport, "_open_request", open_request)
    assert llm_transport.request_json("https://example/v1", {}, {}, retries=1) == {"ok": True}
    assert len(calls) == 2


class _JSONResponse:
    def __init__(self, payload: dict, *, status: int = 200, content_type: str = "application/json"):
        self.headers = {"Content-Type": content_type}
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self): return self
    def __exit__(self, *_args): return False
    def read(self): return self._body


def test_sse_handles_ping_reasoning_usage_then_content_and_done(monkeypatch):
    seen = []
    response = _SSEStream(
        b': ping\n\n'
        b'data: {"id":"1","choices":[{"delta":{"reasoning_content":"suy nghi..."}}]}\n\n'
        b'data: {"id":"1","choices":[{"delta":{"content":"Xin "}}]}\n\n'
        b'data: {"id":"1","choices":[{"delta":{"content":"chao!"}}]}\n\n'
        b'data: {"id":"1","choices":[],"usage":{"total_tokens":42}}\n\n'
        b'data: [DONE]\n\n')
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    text, streamed = llm_transport.request_text(
        "https://example/v1/chat/completions", {"model": "m"}, {},
        on_delta=lambda delta, count: seen.append((delta, count)), retries=0,
    )
    assert (text, streamed) == ("Xin chao!", True)
    assert seen == [("Xin ", 4), ("chao!", 9)]


def test_sse_reasoning_only_with_finish_reason_length_reports_cause(monkeypatch):
    response = _SSEStream(
        b'data: {"id":"1","choices":[{"delta":{"reasoning_content":"thinking tokens"},"finish_reason":null}]}\n\n'
        b'data: {"id":"1","choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
        b'data: [DONE]\n\n')
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    with pytest.raises(llm_transport.LLMEmptyResponse) as exc_info:
        llm_transport.request_text("https://example/v1/chat/completions", {"model": "m"}, {}, retries=0)
    message = str(exc_info.value)
    assert "finish_reason=length" in message
    assert "max_tokens" in message
    assert exc_info.value.diagnostics["reasoning_len"] == len("thinking tokens")
    assert exc_info.value.diagnostics["content_len"] == 0


def test_stream_true_but_json_response_parses_content_blocks(monkeypatch):
    response = _JSONResponse({
        "choices": [{
            "message": {"content": [{"type": "text", "text": "Phan 1 "}, {"type": "text", "text": "Phan 2"}]},
            "finish_reason": "stop",
        }]
    })
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    text, streamed = llm_transport.request_text(
        "https://example/v1/chat/completions", {"model": "m"}, {}, stream=True, retries=0,
    )
    assert (text, streamed) == ("Phan 1 Phan 2", False)


def test_stream_true_http_200_json_error_reports_message_and_redacts_secret(monkeypatch):
    response = _JSONResponse({"error": {"message": "Bad token sk-1234567890abcdef"}})
    monkeypatch.setattr(llm_transport, "_open_request", lambda *_args, **_kwargs: response)
    with pytest.raises(llm_transport.LLMEmptyResponse) as exc_info:
        llm_transport.request_text(
            "https://example/v1/chat/completions", {"model": "m"}, {}, stream=True, retries=0,
        )
    message = str(exc_info.value)
    assert "Bad token" in message
    assert "sk-1234567890abcdef" not in message
    assert "[redacted]" in message
    assert exc_info.value.diagnostics["status"] == 200
    assert "error" in exc_info.value.diagnostics["top_keys"]


def test_effective_llm_max_tokens_headroom_for_high_effort():
    from src.backend.audio_generation_service import effective_llm_max_tokens
    assert effective_llm_max_tokens({}, effort="") == 12000
    assert effective_llm_max_tokens({}, effort="high") == 24000
    assert effective_llm_max_tokens({"max_tokens": 32000}, effort="high") == 32000


def test_cancel_button_hidden_and_disabled_after_request_failure():
    from src.frontend.app import VideDesktopApp

    class _FakeVar:
        def __init__(self, value): self._value = value
        def get(self): return self._value
        def set(self, value): self._value = value

    class _FakeWidget:
        def __init__(self):
            self.state = "normal"
            self.text = ""
            self.packed = False
            self.pack_calls = []

        def configure(self, **kwargs):
            if "state" in kwargs: self.state = kwargs["state"]
            if "text" in kwargs: self.text = kwargs["text"]

        def pack(self, **kwargs):
            self.packed = True
            self.pack_calls.append(kwargs)

        def pack_forget(self):
            self.packed = False

        def get(self):
            return self.text

    class _FakeController:
        chapter_count = 1
        main_character = "Nam"
        ending = "Good Ending"
        voice_gender = "Nữ"
        genres = ["Kinh dị"]
        model_type = "third_party_gateway"
        gateway_model = "test-model"
        gateway_account_name = "Default"
        gateway_secret_ref = "env:TEST_KEY"
        official_model = "m"
        llm_effort = "high"
        script_step_status = "Chưa chạy"
        tts_step_status = "Chưa chạy"
        tts_mode = "vieneu"
        tts_progress = 0.0
        generated_script_text = ""
        audio_role_mode = "multi"
        _llm_cancel_event = None
        def generate_audio(self, **_kwargs):
            raise RuntimeError("Bước 1: lỗi thử nghiệm")
        def chapter_selector_items(self, *_args):
            return []

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = _FakeController()
    app.theme_mode = "light"
    app.chapter = _FakeWidget()
    app.chapter.text = "1"
    app.character = _FakeVar("Nam")
    app.ending = _FakeVar("Good Ending")
    app.voice = _FakeVar("Nữ")
    app.config_test_status = _FakeWidget()
    app.llm_progress_label = _FakeWidget()
    app.run_test_button = _FakeWidget()
    app._active_llm_cancel_button = _FakeWidget()
    logged = []
    app._log = lambda level, msg: logged.append((level, msg))

    result = app._run_configuration_test()
    assert result["ok"] is False
    assert app._active_llm_cancel_button.state == "disabled"
    assert app._active_llm_cancel_button.packed is False
    assert app.controller._llm_cancel_event is None
    assert "LLM: request đã kết thúc hoặc thất bại." in app.llm_progress_label.text
    assert logged and logged[-1][0] == "ERROR"
    assert "lỗi thử nghiệm" in logged[-1][1]


def test_atomic_write_json_retries_on_permission_error_and_cleans_tmp(tmp_path, monkeypatch):
    import os
    from src.backend import api_config_service

    target = tmp_path / "chapters.json"
    real_replace = os.replace
    attempts = []

    def flaky_replace(src, dst):
        attempts.append((src, dst))
        if len(attempts) == 1:
            raise PermissionError(5, "Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(api_config_service.os, "replace", flaky_replace)
    payload = {"project_id": "p1", "chapters": [], "idea": "thử nghiệm retry"}
    api_config_service._atomic_write_json(target, payload)

    assert len(attempts) == 2
    assert json.loads(target.read_text(encoding="utf-8")) == payload
    assert list(tmp_path.glob("*.tmp")) == []


def test_cancel_step1_resets_stuck_stop_ui_and_buttons():
    import threading
    from src.frontend.app import VideDesktopApp

    class _FakeVar:
        def __init__(self, value): self._value = value
        def get(self): return self._value
        def set(self, value): self._value = value

    class _FakeWidget:
        def __init__(self, text="", state="normal"):
            self.state = state
            self.text = text
            self.packed = True
            self.value = 0.5

        def configure(self, **kwargs):
            if "state" in kwargs: self.state = kwargs["state"]
            if "text" in kwargs: self.text = kwargs["text"]

        def cget(self, key):
            if key == "text": return self.text
            return None

        def pack(self, **_kwargs):
            self.packed = True

        def pack_forget(self):
            self.packed = False

        def get(self):
            return self.text

        def set(self, value):
            self.value = value

    class _FakeController:
        chapter_count = 1
        main_character = "Nam"
        ending = "Good Ending"
        voice_gender = "Nữ"
        genres = ["Kinh dị"]
        model_type = "third_party_gateway"
        gateway_model = "test-model"
        gateway_account_name = "Default"
        gateway_secret_ref = "env:TEST_KEY"
        official_model = "m"
        llm_effort = "high"
        script_step_status = "Chưa chạy"
        tts_step_status = "Chưa chạy"
        tts_mode = "vieneu"
        tts_progress = 0.0
        generated_script_text = ""
        audio_role_mode = "multi"
        _llm_cancel_event = None
        _stop_chapter_batch = threading.Event()
        def generate_audio(self, **_kwargs):
            raise RuntimeError("Bước 1: đã hủy request LLM theo yêu cầu; bản thảo trước đó được giữ nguyên.")
        def chapter_selector_items(self, *_args):
            return []

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = _FakeController()
    app.controller._stop_chapter_batch.set()
    app.theme_mode = "light"
    app._batch_running = True
    app.chapter = _FakeWidget("1")
    app.character = _FakeVar("Nam")
    app.ending = _FakeVar("Good Ending")
    app.voice = _FakeVar("Nữ")
    app.config_test_status = _FakeWidget()
    app.llm_progress_label = _FakeWidget()
    app.run_test_button = _FakeWidget()
    app._active_llm_cancel_button = _FakeWidget()
    app.batch_status_label = _FakeWidget("Đã yêu cầu dừng; đang chờ chương hiện tại hoàn tất.")
    app.stop_batch_button = _FakeWidget("Dừng sau chương hiện tại", state="normal")
    app.batch_progress_bar = _FakeWidget()
    app.tts_progress_bar = _FakeWidget()
    app._log = lambda _level, _msg: None

    result = app._run_configuration_test()
    assert result["ok"] is False
    assert "đang chờ chương hiện tại hoàn tất" not in app.batch_status_label.text.casefold()
    assert app.batch_status_label.text == "Đã hủy theo yêu cầu."
    assert app.llm_progress_label.text == "Đã hủy theo yêu cầu."
    assert app.stop_batch_button.state == "disabled"
    assert app.run_test_button.state == "normal"
    assert app._active_llm_cancel_button.state == "disabled"
    assert app._active_llm_cancel_button.packed is False
    assert app._batch_running is False
    assert app.controller._stop_chapter_batch.is_set() is False
    assert app.batch_progress_bar.value == 0
    assert app.tts_progress_bar.value == 0


def test_generation_config_does_not_fallback_to_other_official_vendor(tmp_path):
    from src.frontend.app import DesktopAppController

    config_path = tmp_path / "api_config.json"
    config_path.write_text(json.dumps({
        "providers": [
            {
                "provider_id": "official_anthropic",
                "vendor": "anthropic",
                "source_type": "official",
                "base_url": "https://api.anthropic.com/v1",
                "capability_groups": ["llm"],
                "auth": {"secret_ref": "env:ANTHROPIC_KEY", "auth_scheme": "bearer"},
                "models": [{"model_id": "claude-sonnet-5-5", "capability_group": "llm", "roles": ["writer"]}],
            }
        ],
        "group_defaults": {},
    }), encoding="utf-8")

    controller = DesktopAppController(
        account_config_path=tmp_path / "accounts.json",
        api_config_path=config_path,
        audio_preferences_path=tmp_path / "audio_prefs.json",
        draft_path=tmp_path / "chapters.json",
    )
    controller.model_type = "official"
    controller.official_llm = "Gemini"
    controller.official_model = "gemini-4-neon"
    controller.account_name = "Default"

    with pytest.raises(RuntimeError) as exc_info:
        controller._generation_config()

    msg = str(exc_info.value)
    assert "Gemini" in msg
    assert "official_google" in msg


def test_finish_success_handles_persist_error_and_resets_ui():
    from src.frontend.app import VideDesktopApp

    class _FakeVar:
        def __init__(self, value): self._value = value
        def get(self): return self._value
        def set(self, value): self._value = value

    class _FakeWidget:
        def __init__(self, text="", state="normal"):
            self.state = state
            self.text = text
            self.packed = True
            self.value = 0.7

        def configure(self, **kwargs):
            if "state" in kwargs: self.state = kwargs["state"]
            if "text" in kwargs: self.text = kwargs["text"]

        def cget(self, key):
            if key == "text": return self.text
            return None

        def pack(self, **_kwargs):
            self.packed = True

        def pack_forget(self):
            self.packed = False

        def get(self):
            return self.text

        def set(self, value):
            self.value = value

    class _FakeController:
        chapter_count = 1
        main_character = "Nam"
        ending = "Good Ending"
        voice_gender = "Nữ"
        genres = ["Kinh dị"]
        model_type = "official"
        official_model = "gemini-4-neon"
        gateway_model = ""
        gateway_account_name = "Default"
        llm_effort = ""
        script_step_status = "Chưa chạy"
        tts_step_status = "Chưa chạy"
        tts_mode = "vieneu"
        tts_progress = 0.0
        generated_script_text = "Noi dung chuong 1"
        selected_chapter_number = 1
        audio_role_mode = "multi"
        _llm_cancel_event = None
        def generate_audio(self, **_kwargs):
            self.script_step_status = "Hoàn tất"
            return {"ok": True, "script_text": self.generated_script_text}
        def _persist_script_draft(self):
            raise PermissionError(5, "Access is denied")
        def chapter_selector_items(self, *_args):
            return []

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = _FakeController()
    app.theme_mode = "light"
    app.chapter = _FakeWidget("1")
    app.character = _FakeVar("Nam")
    app.ending = _FakeVar("Good Ending")
    app.voice = _FakeVar("Nữ")
    app.config_test_status = _FakeWidget()
    app.llm_progress_label = _FakeWidget()
    app.run_test_button = _FakeWidget()
    app._active_llm_cancel_button = _FakeWidget()
    app.tts_progress_bar = _FakeWidget()
    logged = []
    app._log = lambda level, msg: logged.append((level, msg))

    result = app._run_configuration_test()
    assert result["ok"] is False
    assert "Access is denied" in result["error"]
    assert app.run_test_button.state == "normal"
    assert app.tts_progress_bar.value == 0
    assert app._active_llm_cancel_button.state == "disabled"
    assert app._active_llm_cancel_button.packed is False
    assert app.controller._llm_cancel_event is None
    assert any(level == "ERROR" and "lưu bản thảo thất bại" in msg for level, msg in logged)


def test_run_script_step_force_rewrites_selected_rendered_chapter_only(tmp_path):
    from src.frontend.app import DesktopAppController

    config_path = tmp_path / "api_config.json"
    config_path.write_text(json.dumps({
        "providers": [
            {
                "provider_id": "official_google",
                "vendor": "google",
                "source_type": "official",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "capability_groups": ["llm"],
                "auth": {"secret_ref": "env:GOOGLE_KEY", "auth_scheme": "header_api_key"},
                "models": [{"model_id": "gemini-4-neon", "capability_group": "llm", "roles": ["writer"]}],
            }
        ],
        "group_defaults": {},
    }), encoding="utf-8")

    old_audio = tmp_path / "ch1.mp3"
    old_audio.write_bytes(b"fake-audio-1")
    other_audio = tmp_path / "ch2.mp3"
    other_audio.write_bytes(b"fake-audio-2")

    draft_path = tmp_path / "chapters.json"
    controller = DesktopAppController(
        account_config_path=tmp_path / "accounts.json",
        api_config_path=config_path,
        audio_preferences_path=tmp_path / "audio_prefs.json",
        draft_path=draft_path,
    )
    controller.model_type = "official"
    controller.official_llm = "Gemini"
    controller.official_model = "gemini-4-neon"
    controller.official_configured = True
    controller.official_secret_ref = "env:GOOGLE_KEY"
    controller.genres = ["Kinh dị"]
    controller.chapter_count = 2
    controller.chapters = [
        {
            "chapter_index": 1,
            "script_text": "Noi dung cu chuong 1 " * 100,
            "generation_request": {"ending": "Bad Ending"},
            "tts_config": {"mode": "vieneu"},
            "audio_path": str(old_audio),
            "status": "rendered",
            "video_path": "stale.mp4",
        },
        {
            "chapter_index": 2,
            "script_text": "Noi dung chuong 2 giu nguyen",
            "generation_request": {"ending": "Open Ending"},
            "tts_config": {"mode": "vieneu"},
            "audio_path": str(other_audio),
            "status": "rendered",
        },
    ]
    controller.selected_chapter_index = 0
    controller.selected_chapter_number = 1
    controller.generated_script_text = controller.chapters[0]["script_text"]

    captured = {}

    def fake_service(_cfg, req, **_kwargs):
        captured["req"] = dict(req)
        return {"ok": True, "script_text": "Noi dung moi hoan toan cho chuong 1"}

    # Update UI settings before rewriting
    controller.ending = "Good Ending"
    controller.main_character = "Nữ"
    controller.narrative_style = "first_person_healing"

    result = controller.run_script_step(service=fake_service)
    assert result["ok"] is True
    assert captured["req"]["chapter_index"] == 1
    assert captured["req"]["ending"] == "Good Ending"
    assert captured["req"]["character"] == "Nữ"
    assert captured["req"]["narrative_style"] == "first_person_healing"
    assert "Noi dung cu chuong 1" not in json.dumps(captured["req"], ensure_ascii=False)

    ch1 = next(c for c in controller.chapters if c["chapter_index"] == 1)
    ch2 = next(c for c in controller.chapters if c["chapter_index"] == 2)
    assert ch1["script_text"] == "Noi dung moi hoan toan cho chuong 1"
    assert ch1["audio_path"] == ""
    assert ch1["status"] == "draft"
    assert "video_path" not in ch1
    assert ch2["script_text"] == "Noi dung chuong 2 giu nguyen"
    assert ch2["audio_path"] == str(other_audio)
    assert ch2["status"] == "rendered"

    persisted = json.loads(draft_path.read_text(encoding="utf-8"))
    pch1 = next(c for c in persisted["chapters"] if c["chapter_index"] == 1)
    assert pch1["script_text"] == "Noi dung moi hoan toan cho chuong 1"
    assert pch1["audio_path"] == ""
    assert pch1["status"] == "draft"

    selector = {item["chapter_index"]: item["status"] for item in controller.chapter_selector_items(2)}
    assert selector[1] == "Đã tạo"
    assert selector[2] == "Đã có voice"


def test_batch_render_clears_stop_flag_logs_per_chapter_and_resets_ui_on_error():
    import threading
    from src.frontend.app import VideDesktopApp

    class _FakeRoot:
        def __init__(self):
            self.callbacks = []
        def after(self, _delay, fn):
            fn()

    class _FakeWidget:
        def __init__(self, text="", state="normal"):
            self.text = text
            self.state = state
            self.packed = False
            self.value = 0.5
        def configure(self, **kwargs):
            if "text" in kwargs: self.text = kwargs["text"]
            if "state" in kwargs: self.state = kwargs["state"]
        def cget(self, key):
            return self.text if key == "text" else None
        def pack(self, **_kwargs):
            self.packed = True
        def pack_forget(self):
            self.packed = False
        def set(self, value):
            self.value = value

    class _FakeController:
        def __init__(self):
            self._stop_chapter_batch = threading.Event()
            self._stop_chapter_batch.set()
            self.was_cleared_on_start = False
        def render_chapters(self, indices, combine=False, skip_rendered=True, progress_callback=None):
            self.was_cleared_on_start = not self._stop_chapter_batch.is_set()
            progress_callback({"chapter_index": 1, "position": 1, "total": 2, "completed": 0, "errors": 0, "skipped": 0, "char_count": 500, "state": "running"})
            progress_callback({"chapter_index": 1, "position": 1, "total": 2, "completed": 0, "errors": 1, "skipped": 0, "char_count": 500, "elapsed_seconds": 1.2, "error": "TTS timeout", "state": "complete"})
            progress_callback({"chapter_index": 2, "position": 2, "total": 2, "completed": 0, "errors": 1, "skipped": 0, "char_count": 600, "state": "running"})
            progress_callback({"chapter_index": 2, "position": 2, "total": 2, "completed": 1, "errors": 1, "skipped": 0, "char_count": 600, "elapsed_seconds": 2.0, "error": None, "state": "complete"})
            return {"ok": False, "chapters": [{"chapter_index": 2}], "skipped": [], "errors": [{"chapter_index": 1, "error": "TTS timeout"}], "stopped": False}

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.root = _FakeRoot()
    app.controller = _FakeController()
    app._batch_running = False
    app.batch_progress_frame = _FakeWidget()
    app.batch_progress_bar = _FakeWidget()
    app.batch_status_label = _FakeWidget()
    app.stop_batch_button = _FakeWidget("Dừng sau chương hiện tại", state="disabled")
    app.render_selected_button = _FakeWidget(state="normal")
    app.run_test_button = _FakeWidget("Chạy thử · Bước 1", state="disabled")
    logged = []
    refreshed = []
    app._log = lambda level, msg: logged.append((level, msg))
    app._refresh_chapter_selector = lambda: refreshed.append(1)

    done = threading.Event()
    orig_refresh = app._refresh_chapter_selector
    def _track_refresh():
        orig_refresh()
        if len(refreshed) >= 3:
            done.set()
    app._refresh_chapter_selector = _track_refresh

    res = app._render_chapter_indices([1, 2])
    assert res["ok"] is True
    assert done.wait(timeout=2.0)

    assert app.controller.was_cleared_on_start is True
    assert app._batch_running is False
    assert app.stop_batch_button.state == "disabled"
    assert app.stop_batch_button.packed is False
    assert app.batch_progress_bar.value == 0
    assert app.run_test_button.state == "normal"
    assert len(refreshed) >= 3
    assert any(lv == "INFO" and "Bắt đầu render Chương 1" in msg for lv, msg in logged)
    assert any(lv == "ERROR" and "Chương 1" in msg and "TTS timeout" in msg for lv, msg in logged)
    assert any(lv == "INFO" and "Hoàn tất render Chương 2" in msg for lv, msg in logged)


def test_sync_story_segmented_buttons_sets_exact_values_and_defaults():
    from src.frontend.app import VideDesktopApp

    class _FakeControl:
        def __init__(self):
            self.value = None
        def set(self, value):
            self.value = value

    class _FakeController:
        main_character = "INVALID"
        ending = ""

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = _FakeController()
    app.character = _FakeControl()
    app.character_segmented = _FakeControl()
    app.ending = _FakeControl()
    app.ending_segmented = _FakeControl()

    app._sync_story_segmented_buttons()
    assert app.character.value == "Nam"
    assert app.character_segmented.value == "Nam"
    assert app.ending.value == "Good Ending"
    assert app.ending_segmented.value == "Good Ending"

    app.controller.main_character = "Nữ"
    app.controller.ending = "Open Ending"
    app._sync_story_segmented_buttons()
    assert app.character_segmented.value == "Nữ"
    assert app.ending_segmented.value == "Open Ending"

    app.controller.main_character = "nu"
    app.controller.ending = "bad_ending"
    app._sync_story_segmented_buttons()
    assert app.character_segmented.value == "Nữ"
    assert app.ending_segmented.value == "Bad Ending"


def test_chapter_continuity_context_collects_locked_bible_completed_beats_and_hook():
    from src.frontend.app import DesktopAppController

    chapters = [
        {"chapter_index": 1, "script_text": "Lan đọc lá thư đề ngày 12/12.\n\nCô bước lên tàu." ,
         "generation_request": {"beats": ["Lan đọc thư"], "character": "Nữ", "genres": ["Trinh thám"]}},
        {"chapter_index": 2, "script_text": "Con tàu rời bến lúc 21 giờ.",
         "generation_request": {"beats": ["Lan rời đảo"]}},
    ]
    context = DesktopAppController._chapter_continuity_context(chapters, 3)
    assert context["story_bible"]["locked_from_chapter_1"]["script_text"] == chapters[0]["script_text"]
    assert context["story_bible"]["locked_from_chapter_1"]["generation_request"]["character"] == "Nữ"
    assert [item["chapter_index"] for item in context["completed_beats"]] == [1, 2]
    assert context["completed_beats"][1]["beats"] == ["Lan rời đảo"]
    assert context["completed_beats"][1]["completed_chapter_text"] == chapters[1]["script_text"]
    assert context["previous_chapter_hook"] == "Con tàu rời bến lúc 21 giờ."


def test_bad_ending_final_chapter_prompt_and_review_enforcement(monkeypatch):
    from src.backend import audio_generation_service as ags
    from src.backend.creative_support_service import analyze_consistency_review

    captured = {"calls": []}

    def fake_llm_call(_endpoint, payload, _token):
        captured["calls"].append(payload.get("messages", []))
        response_text = {
            1: " ".join(["bi"] * 1510),
            2: json.dumps({"verdict": "FAIL", "failures": ["Sai mốc ngày."], "rewrite_instruction": "Viết lại toàn bộ."}),
            3: " ".join(["vietlai"] * 1510),
            4: json.dumps({"verdict": "PASS", "failures": [], "rewrite_instruction": ""}),
        }[len(captured["calls"])]
        return {
            "choices": [{
                "message": {"content": response_text},
                "finish_reason": "stop",
            }]
        }

    monkeypatch.setattr(ags, "resolve_secret_ref", lambda _ref: "fake-token-for-test")
    config = {
        "provider": {
            "provider_id": "gw",
            "display_name": "Test GW",
            "vendor": "custom",
            "base_url": "https://example.com/v1",
            "auth": {"secret_ref": "env:FAKE_KEY"},
        },
        "model": "test-model",
        "llm_settings": {"stream": False},
    }
    request = {
        "_step": "script",
        "genres": ["Trinh thám", "Kinh dị"],
        "ending": "Bad Ending",
        "chapter_index": 3,
        "total_chapters": 3,
        "chapter_count": 3,
        "audio_mode": "single",
        "story_bible": {"locked_from_chapter_1": {"chapter_index": 1, "script_text": "Lan phát hiện thư đề ngày 12/12."}, "locked_fields": ["tên nhân vật", "xưng hô", "địa danh", "mốc thời gian/ngày tháng", "đạo cụ quan trọng"]},
        "completed_beats": [{"chapter_index": 1, "beats": ["Lan tìm bản đồ"], "completed_chapter_text": "Lan tìm bản đồ."}, {"chapter_index": 2, "beats": ["Lan rời đảo"], "completed_chapter_text": "Lan rời đảo."}],
        "previous_chapter_hook": "Con tàu rời bến lúc 21 giờ; Lan vẫn giữ chiếc bản đồ ướt.",
    }
    res = ags.generate_audio_preview(config, request, llm_call=fake_llm_call)
    assert res["ok"] is True

    system_msg = captured["calls"][0][0]["content"]
    user_msg = captured["calls"][0][1]["content"]
    assert "Bad Ending" in system_msg
    assert "NGỮ CẢNH HƯ CẤU" in user_msg
    assert "trinh thám" in user_msg.casefold()
    assert "kinh dị" in user_msg.casefold()
    assert "KẾT THÚC BAD ENDING — ĐÂY LÀ CHƯƠNG CUỐI" in user_msg
    assert "CẤM kết mở" in user_msg
    assert "bittersweet healing" in user_msg
    assert "không thể đảo ngược" in user_msg
    assert "dừng gọn tại cliffhanger" not in user_msg
    assert "STORY BIBLE ĐÃ KHÓA TỪ CHƯƠNG 1" in user_msg
    assert "12/12" in user_msg and "CẤM đổi tên" in user_msg and "CẤM sửa" in user_msg
    assert "completed_beats" in user_msg and "Lan tìm bản đồ" in user_msg
    assert "HOOK CUỐI CHƯƠNG 2" in user_msg and "Con tàu rời bến" in user_msg
    assert "CẤU TRÚC TRUYỆN 3 CHƯƠNG — CHƯƠNG 3" in user_msg

    from src.backend.creative_support_service import build_continuity_review_prompt
    review_prompt = build_continuity_review_prompt(
        story_bible=request["story_bible"], completed_beats=request["completed_beats"],
        previous_chapter_hook=request["previous_chapter_hook"], draft="Lan khóa cửa.",
        chapter_index=3, total_chapters=3, ending="Bad Ending",
    )
    assert "STORY BIBLE" in review_prompt and "completed_beats" in review_prompt
    assert "Con tàu rời bến" in review_prompt
    for required_check in ("tên nhân vật", "Nhảy ngược thời gian", "Lặp lại biến cố chính", "Bad Ending"):
        assert required_check in review_prompt
    assert "-> FAIL" in review_prompt and "viết lại TOÀN BỘ chương" in review_prompt
    assert len(captured["calls"]) == 4
    assert "SUB-AGENT RÀ SOÁT NỐI CHƯƠNG" in captured["calls"][1][1]["content"]
    assert "STORY BIBLE ĐÃ KHÓA TỪ CHƯƠNG 1" in captured["calls"][1][1]["content"]
    assert "SUB-AGENT RÀ SOÁT KẾT LUẬN FAIL" in captured["calls"][2][1]["content"]
    assert "VIẾT LẠI TOÀN BỘ CHƯƠNG" in captured["calls"][2][1]["content"]
    assert "Lan tìm bản đồ" in captured["calls"][2][1]["content"]
    assert captured["calls"][3][1]["content"].startswith("SUB-AGENT RÀ SOÁT NỐI CHƯƠNG")

    review = analyze_consistency_review(
        "Mọi người khép lại câu chuyện trong cảm giác bình yên và tia hy vọng cho ngày mai.",
        ending="Bad Ending",
        chapter_index=3,
        total_chapters=3,
        story_bible=request["story_bible"],
        completed_beats=request["completed_beats"],
        previous_chapter_hook=request["previous_chapter_hook"],
    )
    assert review["verdict"] == "FAIL" and review["rewrite_required"] is True
    assert any(n["category"] == "ending_alignment" and "KHÔNG ĐẠT Bad Ending" in n["message"] for n in review["notes"])


def test_load_script_draft_normalizes_missing_status_and_selector_enables_view(tmp_path):
    from src.frontend.app import DesktopAppController, VideDesktopApp

    project_dir = tmp_path / "proj1"
    project_dir.mkdir(parents=True, exist_ok=True)
    draft_path = project_dir / "chapters.json"
    draft_path.write_text(json.dumps({
        "project_id": "proj1",
        "selected_chapter_number": 1,
        "chapters": [
            {"chapter_index": 1, "script_text": "Noi dung chuong 1", "status": None, "audio_path": ""},
            {"chapter_index": 2, "script_text": "Noi dung chuong 2", "audio_path": ""},
            {"chapter_index": 3, "script_text": "Noi dung chuong 3", "status": "draft", "audio_path": ""},
        ],
    }), encoding="utf-8")

    controller = DesktopAppController(
        account_config_path=tmp_path / "accounts.json",
        api_config_path=tmp_path / "api_config.json",
        audio_preferences_path=tmp_path / "audio_prefs.json",
        draft_path=draft_path,
    )
    statuses = {c["chapter_index"]: c.get("status") for c in controller.chapters}
    assert statuses == {1: "draft", 2: "draft", 3: "draft"}

    class _FakeWidget:
        def __init__(self):
            self.state = "disabled"
            self.values = []
        def configure(self, **kwargs):
            if "state" in kwargs: self.state = kwargs["state"]
            if "values" in kwargs: self.values = kwargs["values"]
        def get(self): return "3"

    class _FakeVar:
        def __init__(self): self.value = ""
        def set(self, v): self.value = v

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = controller
    app.chapter = _FakeWidget()
    app.chapter_selector = _FakeWidget()
    app.chapter_selector_var = _FakeVar()
    app.script_draft_button = _FakeWidget()
    app.render_selected_button = _FakeWidget()

    app._chapter_selector_changed("Chương 1 · Đã tạo")
    assert controller.generated_script_text == "Noi dung chuong 1"
    assert app.script_draft_button.state == "normal"
    assert app.render_selected_button.state == "normal"

    app._chapter_selector_changed("Chương 2 · Đã tạo")
    assert controller.generated_script_text == "Noi dung chuong 2"
    assert app.script_draft_button.state == "normal"
    assert app.render_selected_button.state == "normal"
