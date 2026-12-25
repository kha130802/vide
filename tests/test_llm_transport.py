from __future__ import annotations

import io
import json
import urllib.error

import pytest

from src.backend import llm_transport


class _SSEStream:
    def __init__(self, raw: bytes):
        self.headers = {"Content-Type": "text/event-stream"}
        self.fp = type("FP", (), {"raw": type("Raw", (), {"_sock": type("Sock", (), {"settimeout": lambda *_: None})()})()})()
        self._raw = io.BytesIO(raw)
    def __enter__(self): return self
    def __exit__(self, *_args): return False
    def read1(self, size): return self._raw.read(size)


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
        tts_progress = 0.0
        _llm_cancel_event = None
        def generate_audio(self, **_kwargs):
            raise RuntimeError("Bước 1: lỗi thử nghiệm")
        def chapter_selector_items(self, *_args):
            return []

    app = VideDesktopApp.__new__(VideDesktopApp)
    app.controller = _FakeController()
    app.colors = {"muted": "#888"}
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
