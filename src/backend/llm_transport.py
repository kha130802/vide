"""Small provider-neutral HTTP transport with split timeouts and cancellable SSE reads.

Uses only the Python standard library so desktop installs need no new runtime
packages. Connect failures may be retried; once response headers arrive, a read
failure is never replayed because the provider may already have spent tokens.
"""
from __future__ import annotations

import http.client
import json
import logging
import re
import select
import socket
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Callable

_logger = logging.getLogger(__name__)
_ORIGINAL_URLOPEN = urllib.request.urlopen


def is_native_urlopen() -> bool:
    """Whether the stdlib transport is using the unpatched production opener."""
    return urllib.request.urlopen is _ORIGINAL_URLOPEN


class LLMCancelled(RuntimeError):
    """A user cancelled an in-flight LLM request."""


class LLMConnectTimeout(TimeoutError):
    """The TCP/TLS connection did not complete before connect_timeout."""


class LLMReadTimeout(TimeoutError):
    """No response bytes arrived before read_timeout."""
    def __init__(self, waited: float = 0.0, *, received: int = 0):
        self.waited = float(waited)
        self.received = int(received)
        super().__init__(f"read timeout after {self.waited:.1f}s")


class LLMStreamIncomplete(RuntimeError):
    """The server closed an SSE stream without a terminal event."""


class LLMHTTPError(RuntimeError):
    def __init__(self, code: int, body: str = "") -> None:
        self.code = code
        self.body = body[:500]
        detail = redact_secrets(body, max_length=200) if body else ""
        message = f"HTTP {code}"
        if detail:
            message += f" - {detail}"
        super().__init__(message)


class LLMEmptyResponse(RuntimeError):
    """The provider returned no usable text; carries safe diagnostic metadata."""
    def __init__(self, message: str, diagnostics: dict[str, Any] | None = None) -> None:
        self.diagnostics = dict(diagnostics or {})
        super().__init__(message)


def redact_secrets(value: Any, token: str = "", *, max_length: int = 200) -> str:
    """Return a short single-line preview with credentials/tokens redacted."""
    try:
        text = value.decode("utf-8", errors="replace") if isinstance(value, (bytes, bytearray)) else str(value or "")
    except Exception:
        return "<unreadable>"
    if token:
        text = text.replace(token, "[redacted]")
    text = re.sub(
        r"(?i)([\"']?(?:authorization|x-api-key|api[_ -]?key|access[_ -]?token|secret|key)[\"']?\s*[:=]\s*)[\"']?([^\s,;\"'}]+)",
        r"\1[redacted]",
        text,
    )
    text = re.sub(r"(?i)\bBearer\s+[^\s,;\"'}]+", "Bearer [redacted]", text)
    text = re.sub(r"(?i)\b(?:sk-[A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9._-]{16,}|AIza[A-Za-z0-9_-]{20,})\b", "[redacted]", text)
    text = " ".join(text.split())
    return text[:max_length]


def _extract_error_message(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    err = payload.get("error")
    if not err:
        return ""
    if isinstance(err, dict):
        msg = err.get("message") or err.get("error") or err.get("code") or err.get("type")
        return str(msg or json.dumps(err, ensure_ascii=False))
    return str(err)


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                btype = block.get("type")
                if btype in (None, "text", "output_text") and block.get("text") is not None:
                    parts.append(str(block.get("text") or ""))
        return "".join(parts)
    return ""


def _extract_reasoning_text(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    parts: list[str] = []
    for key in ("reasoning_content", "reasoning", "thinking"):
        val = obj.get(key)
        if isinstance(val, str):
            parts.append(val)
        elif isinstance(val, list):
            parts.append(_extract_content_text(val))
    return "".join(parts)


def inspect_response_diagnostics(
    response: Any,
    protocol: str,
    *,
    mode: str = "non_stream",
    status: int | None = None,
    content_type: str = "",
    raw_preview: str = "",
    token: str = "",
) -> dict[str, Any]:
    """Extract safe diagnostic metadata from a JSON response dict."""
    top_keys = sorted(str(k) for k in response.keys()) if isinstance(response, dict) else []
    finish_reason = ""
    content_text = ""
    reasoning_text = ""
    error_message = _extract_error_message(response)
    if isinstance(response, dict):
        if protocol == "anthropic_messages":
            finish_reason = str(response.get("stop_reason") or "")
            blocks = response.get("content")
            if isinstance(blocks, list):
                content_text = "".join(
                    str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
                )
                reasoning_text = "".join(
                    str(b.get("thinking") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "thinking"
                )
        elif protocol == "gemini":
            candidates = response.get("candidates") or []
            if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict):
                cand = candidates[0]
                finish_reason = str(cand.get("finishReason") or "")
                parts = (cand.get("content") or {}).get("parts") or []
                if isinstance(parts, list):
                    for part in parts:
                        if isinstance(part, dict):
                            if part.get("thought") is True:
                                reasoning_text += str(part.get("text") or "")
                            else:
                                content_text += str(part.get("text") or "")
        else:
            choices = response.get("choices") or []
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                choice = choices[0]
                finish_reason = str(choice.get("finish_reason") or "")
                msg = choice.get("message") if isinstance(choice.get("message"), dict) else {}
                delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                content_text = _extract_content_text(msg.get("content")) or _extract_content_text(delta.get("content"))
                if not content_text and isinstance(choice.get("text"), str):
                    content_text = choice["text"]
                reasoning_text = _extract_reasoning_text(msg) or _extract_reasoning_text(delta)
            if not content_text:
                content_text = _extract_json_text(response, protocol)
    preview_source = error_message or raw_preview or (
        json.dumps(response, ensure_ascii=False) if isinstance(response, dict) else str(response or "")
    )
    return {
        "mode": mode,
        "status": status,
        "content_type": content_type,
        "finish_reason": finish_reason,
        "top_keys": top_keys,
        "content_len": len(content_text.strip()),
        "reasoning_len": len(reasoning_text),
        "error_message": redact_secrets(error_message, token) if error_message else "",
        "preview": redact_secrets(preview_source, token),
    }


def format_empty_response_message(diagnostics: dict[str, Any], *, model_effort: str = "") -> str:
    """Build a clear, user-facing Vietnamese explanation from diagnostic metadata."""
    mode = diagnostics.get("mode") or "unknown"
    status = diagnostics.get("status")
    content_type = diagnostics.get("content_type") or "unknown"
    finish_reason = str(diagnostics.get("finish_reason") or "")
    top_keys = diagnostics.get("top_keys") or []
    content_len = int(diagnostics.get("content_len") or 0)
    reasoning_len = int(diagnostics.get("reasoning_len") or 0)
    error_message = str(diagnostics.get("error_message") or "").strip()
    preview = str(diagnostics.get("preview") or "").strip()
    parts = [
        f"mode={mode}",
        f"model={model_effort}" if model_effort else "",
        f"HTTP {status}" if status is not None else "",
        f"content-type={content_type}",
        f"finish_reason={finish_reason or 'none'}",
        f"keys={top_keys}",
        f"content_len={content_len}",
        f"reasoning_len={reasoning_len}",
    ]
    summary = ", ".join(item for item in parts if item)
    if error_message:
        return f"API trả về lỗi: {error_message} ({summary})"
    if content_len == 0 and (reasoning_len > 0 or finish_reason == "length"):
        return (
            "Model dùng hết token cho suy luận / finish_reason="
            f"{finish_reason or 'none'} (content rỗng, reasoning_len={reasoning_len}). "
            f"Hãy tăng max_tokens hoặc hạ mức Effort. [{summary}]"
        )
    detail = f" · preview={preview}" if preview else ""
    return f"API LLM không trả về văn bản hợp lệ ({summary}{detail})."


def _close_response(response: Any) -> None:
    """Close a response before abandoning a timed-out buffered reader."""
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _open_request(request: urllib.request.Request, *, connect_timeout: float,
                  read_timeout: float):
    """Open with a short connect timeout and a separately extended socket timeout."""
    timeout = max(15.0, float(connect_timeout))
    socket_read_timeout = max(1.0, float(read_timeout))
    _logger.info("LLM transport timeout configured: connect_timeout=%ss read_timeout=%ss",
                 timeout, socket_read_timeout)
    # Preserve monkeypatch-friendly tests and integrations that replace urlopen;
    # production uses a custom opener to switch socket timeout after connect.
    if urllib.request.urlopen is not _ORIGINAL_URLOPEN:
        # Tests and adapters replacing urlopen own their timeout semantics.
        if not any(key.lower() == "content-type" for key in request.headers):
            request.add_header("Content-Type", "application/json")
        return urllib.request.urlopen(request, timeout=max(timeout, float(read_timeout)))

    class SplitHTTPConnection(http.client.HTTPConnection):
        def connect(self):
            self.timeout = timeout
            try:
                super().connect()
            except (socket.timeout, TimeoutError) as exc:
                raise LLMConnectTimeout from exc
            if self.sock is not None:
                # HTTPConnection leaves the connect timeout on the live socket.
                self.sock.settimeout(socket_read_timeout)
                _logger.info("LLM transport timeout: connect_timeout=%ss read_timeout=%ss protocol=http",
                             timeout, socket_read_timeout)

        def getresponse(self):
            try:
                return super().getresponse()
            except (socket.timeout, TimeoutError) as exc:
                # Request bytes may already have reached the provider: never replay.
                raise LLMReadTimeout from exc

    class SplitHTTPSConnection(http.client.HTTPSConnection):
        def connect(self):
            self.timeout = timeout
            try:
                super().connect()
            except (socket.timeout, TimeoutError) as exc:
                raise LLMConnectTimeout from exc
            if self.sock is not None:
                # HTTPConnection leaves the connect timeout on the live socket.
                self.sock.settimeout(socket_read_timeout)
                _logger.info("LLM transport timeout: connect_timeout=%ss read_timeout=%ss protocol=https",
                             timeout, socket_read_timeout)

        def getresponse(self):
            try:
                return super().getresponse()
            except (socket.timeout, TimeoutError) as exc:
                raise LLMReadTimeout from exc

    class SplitHTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(SplitHTTPConnection, req)

    class SplitHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            context = self._context or ssl.create_default_context()
            return self.do_open(SplitHTTPSConnection, req, context=context)

    if not any(key.lower() == "content-type" for key in request.headers):
        request.add_header("Content-Type", "application/json")
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(), SplitHTTPHandler(), SplitHTTPSHandler())
    return opener.open(request, timeout=max(1.0, float(read_timeout)))


def _cancelled(cancel_event: Any) -> bool:
    return bool(cancel_event is not None and cancel_event.is_set())


def _response_chunks(response: Any, *, read_timeout: float, cancel_event: Any,
                     on_progress: Callable[[int], None] | None = None,
                     on_wait: Callable[[float], None] | None = None):
    """Yield response bytes with one-second cancellation polling and idle timeout."""
    fp = getattr(response, "fp", None)
    raw = getattr(fp, "raw", None)
    sock = getattr(raw, "_sock", None)
    read1 = getattr(response, "read1", None)
    received = 0
    if sock is None or not callable(read1):
        # Lightweight file-like test doubles do not expose a socket.
        if _cancelled(cancel_event):
            raise LLMCancelled("cancelled")
        try:
            chunk = response.read()
        except (socket.timeout, TimeoutError) as exc:
            _close_response(response)
            raise LLMReadTimeout(0.0) from exc
        except OSError as exc:
            if "cannot read from timed out object" not in str(exc).casefold():
                raise
            _close_response(response)
            raise LLMReadTimeout(0.0) from exc
        if chunk:
            if on_progress:
                on_progress(len(chunk))
            yield chunk
        return
    last_data = time.monotonic()
    poll_timeout = min(1.0, max(0.1, float(read_timeout)))
    while True:
        if _cancelled(cancel_event):
            raise LLMCancelled("cancelled")
        try:
            # Wait for readability without changing the socket timeout. A
            # socket timeout poisons BufferedReader and must be terminal.
            fileno = getattr(sock, "fileno", None)
            if callable(fileno) and fileno() >= 0:
                readable, _, _ = select.select([sock], [], [], poll_timeout)
                if not readable:
                    if on_wait:
                        on_wait(time.monotonic() - last_data)
                    if time.monotonic() - last_data >= float(read_timeout):
                        _close_response(response)
                        raise LLMReadTimeout(time.monotonic() - last_data, received=received)
                    continue
            chunk = read1(65536)
        except (socket.timeout, TimeoutError) as exc:
            if _cancelled(cancel_event):
                raise LLMCancelled("cancelled")
            waited = time.monotonic() - last_data
            if on_wait and int(waited) > 0:
                on_wait(waited)
            # A timed-out buffered reader cannot be safely read again: close it
            # immediately rather than triggering OSError on the next line.
            _close_response(response)
            raise LLMReadTimeout(waited, received=received) from exc
        except OSError as exc:
            if "cannot read from timed out object" not in str(exc).casefold():
                raise
            waited = time.monotonic() - last_data
            if on_wait and int(waited) > 0:
                on_wait(waited)
            _close_response(response)
            raise LLMReadTimeout(waited, received=received) from exc
        if not chunk:
            return
        last_data = time.monotonic()
        received += len(chunk)
        if on_progress:
            on_progress(len(chunk))
        yield chunk


def read_response(response: Any, *, read_timeout: float, cancel_event: Any = None,
                  on_progress: Callable[[int], None] | None = None) -> bytes:
    return b"".join(_response_chunks(response, read_timeout=read_timeout,
                                     cancel_event=cancel_event, on_progress=on_progress))


def request_json(url: str, payload: dict[str, Any], headers: dict[str, str], *,
                 connect_timeout: float = 20, read_timeout: float = 300,
                 cancel_event: Any = None, on_progress: Callable[[int], None] | None = None,
                 retries: int = 1) -> dict[str, Any]:
    """Send a JSON request. Retry only connect-time errors or HTTP 429."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request_headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36", **headers}
    for attempt in range(max(0, int(retries)) + 1):
        request = urllib.request.Request(url, data=body, headers=request_headers, method="POST")
        response_received = False
        try:
            with _open_request(request, connect_timeout=connect_timeout,
                               read_timeout=read_timeout) as response:
                response_received = True
                raw = read_response(response, read_timeout=read_timeout,
                                    cancel_event=cancel_event, on_progress=on_progress)
            return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < retries:
                time.sleep(0.2 * (attempt + 1))
                continue
            try:
                excerpt = exc.read(8192).decode("utf-8", errors="replace")
            except Exception:
                excerpt = ""
            raise LLMHTTPError(exc.code, excerpt) from None
        except LLMCancelled:
            raise
        except LLMReadTimeout:
            raise
        except LLMConnectTimeout:
            if attempt < retries:
                time.sleep(0.2 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            # A patched opener's immediate TimeoutError models a connect timeout;
            # after headers, any timeout is a read timeout and never retried.
            if isinstance(exc, TimeoutError) and not response_received and urllib.request.urlopen is not _ORIGINAL_URLOPEN:
                if attempt < retries:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                raise LLMConnectTimeout from None
            if isinstance(exc, (socket.timeout, TimeoutError)) or response_received:
                raise LLMReadTimeout from None
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, (socket.timeout, TimeoutError)):
                if attempt < retries:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                raise LLMConnectTimeout from None
            raise
    raise RuntimeError("unreachable")


def _event_info(event_payload: dict[str, Any], protocol: str) -> dict[str, Any]:
    """Parse one SSE JSON event into text delta, reasoning delta, finish_reason, terminal, and error."""
    info: dict[str, Any] = {
        "delta_text": "",
        "reasoning_delta": "",
        "finish_reason": "",
        "terminal": False,
        "error_message": "",
    }
    if not isinstance(event_payload, dict):
        return info
    top_error = _extract_error_message(event_payload)
    if top_error and event_payload.get("type") != "error":
        info["error_message"] = top_error
        info["terminal"] = True
        return info
    if protocol == "anthropic_messages":
        event_type = event_payload.get("type")
        if event_type == "message_stop":
            info["terminal"] = True
            return info
        if event_type == "message_delta":
            delta = event_payload.get("delta") or {}
            if isinstance(delta, dict) and delta.get("stop_reason"):
                info["finish_reason"] = str(delta["stop_reason"])
            return info
        if event_type == "content_block_delta":
            delta = event_payload.get("delta") or {}
            if isinstance(delta, dict):
                if delta.get("type") == "text_delta":
                    info["delta_text"] = str(delta.get("text") or "")
                elif delta.get("type") == "thinking_delta":
                    info["reasoning_delta"] = str(delta.get("thinking") or "")
            return info
        if event_type == "error":
            error = event_payload.get("error") or {}
            msg = str((error.get("message") if isinstance(error, dict) else error) or "provider stream error")
            info["error_message"] = msg
            info["terminal"] = True
            return info
        return info
    if protocol == "gemini":
        candidates = event_payload.get("candidates") or []
        try:
            candidate = candidates[0]
            parts = candidate.get("content", {}).get("parts", [])
            text_parts: list[str] = []
            reasoning_parts: list[str] = []
            for part in parts:
                if isinstance(part, dict):
                    if part.get("thought") is True:
                        reasoning_parts.append(str(part.get("text") or ""))
                    else:
                        text_parts.append(str(part.get("text") or ""))
            finish_reason = str(candidate.get("finishReason") or "")
            info["delta_text"] = "".join(text_parts)
            info["reasoning_delta"] = "".join(reasoning_parts)
            info["finish_reason"] = finish_reason
            info["terminal"] = bool(finish_reason)
            return info
        except (AttributeError, IndexError, TypeError):
            return info
    if event_payload.get("choices"):
        choice = event_payload["choices"][0] or {}
        if isinstance(choice, dict):
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
            text = _extract_content_text(delta.get("content"))
            if not text and message:
                text = _extract_content_text(message.get("content"))
            if not text and isinstance(choice.get("text"), str):
                text = choice["text"]
            reasoning = _extract_reasoning_text(delta) or _extract_reasoning_text(message)
            finish_reason = str(choice.get("finish_reason") or "")
            info["delta_text"] = text
            info["reasoning_delta"] = reasoning
            info["finish_reason"] = finish_reason
            info["terminal"] = bool(finish_reason)
            return info
    if event_payload.get("type") == "response.output_text.delta":
        info["delta_text"] = str(event_payload.get("delta") or "")
        return info
    if event_payload.get("type") in {"response.completed", "response.done"}:
        info["terminal"] = True
        return info
    return info


def _event_text(event_payload: dict[str, Any], protocol: str) -> tuple[str, bool]:
    """Return a text delta and whether the event is terminal."""
    info = _event_info(event_payload, protocol)
    if info["error_message"]:
        raise LLMHTTPError(400, info["error_message"])
    return info["delta_text"], info["terminal"]


def request_text(url: str, payload: dict[str, Any], headers: dict[str, str], *,
                 protocol: str = "openai_chat_completions", stream: bool = True,
                 connect_timeout: float = 20, read_timeout: float = 300,
                 cancel_event: Any = None,
                 on_delta: Callable[[str, int], None] | None = None,
                 on_wait: Callable[[float], None] | None = None,
                 retries: int = 1) -> tuple[str, bool]:
    """Return (text, used_streaming); falls back once when SSE is unavailable."""
    request_payload = dict(payload)
    request_headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36", **headers}
    if not stream:
        response = request_json(url, request_payload, request_headers,
                                connect_timeout=connect_timeout, read_timeout=read_timeout,
                                cancel_event=cancel_event, retries=retries)
        text = _extract_json_text(response, protocol)
        err_msg = _extract_error_message(response)
        if err_msg or not text:
            diag = inspect_response_diagnostics(
                response, protocol, mode="non_stream", status=200, content_type="application/json"
            )
            raise LLMEmptyResponse(format_empty_response_message(diag), diag)
        return text, False

    if protocol == "gemini" and ":streamGenerateContent" in url:
        fallback_url = url.replace(":streamGenerateContent", ":generateContent").split("?", 1)[0]
    else:
        fallback_url = url
    if protocol != "gemini":
        request_payload["stream"] = True
    request_headers["Accept"] = "text/event-stream, application/json"
    received = 0
    started = time.monotonic()
    last_wait = 0.0

    def counted(size: int) -> None:
        nonlocal received
        received += size

    for attempt in range(max(0, int(retries)) + 1):
        req = urllib.request.Request(url, data=json.dumps(request_payload, ensure_ascii=False).encode("utf-8"),
                                     headers=request_headers, method="POST")
        try:
            response = _open_request(req, connect_timeout=connect_timeout, read_timeout=read_timeout)
        except LLMReadTimeout:
            raise
        except LLMConnectTimeout:
            if attempt < retries:
                time.sleep(0.2 * (attempt + 1))
                continue
            raise
        except urllib.error.HTTPError as exc:
            try:
                error_body = exc.read(8192).decode("utf-8", errors="replace")
            except Exception:
                error_body = ""
            lower = error_body.casefold()
            unsupported = exc.code in {404, 405, 406, 415, 422} or (
                exc.code == 400 and any(word in lower for word in ("stream", "sse", "event-stream")))
            if exc.code == 400 and any(word in lower for word in ("reasoning_effort", "thinkingbudget", "effort", "thinking")):
                raise LLMHTTPError(exc.code, error_body) from None
            if unsupported and "reasoning_effort" not in lower and "effort" not in lower and "thinkingbudget" not in lower:
                _logger.info("LLM SSE unsupported; retrying once without streaming (HTTP %s)", exc.code)
                fallback = dict(payload)
                fallback.pop("stream", None)
                result = request_json(fallback_url, fallback, headers, connect_timeout=connect_timeout,
                                      read_timeout=read_timeout, cancel_event=cancel_event,
                                      retries=retries)
                return _extract_json_text(result, protocol), False
            if exc.code == 429 and attempt < retries:
                time.sleep(0.2 * (attempt + 1))
                continue
            raise LLMHTTPError(exc.code, error_body) from None
        except LLMConnectTimeout:
            if attempt < retries:
                time.sleep(0.2 * (attempt + 1))
                continue
            raise
        except LLMReadTimeout:
            raise
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            if isinstance(exc, TimeoutError) and not isinstance(exc, socket.timeout) and urllib.request.urlopen is not _ORIGINAL_URLOPEN:
                if attempt < retries:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                raise LLMConnectTimeout from None
            if isinstance(exc, (socket.timeout, TimeoutError)):
                raise LLMReadTimeout from None
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, (socket.timeout, TimeoutError)):
                if attempt < retries:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                raise LLMConnectTimeout from None
            raise

        with response:
            http_status = getattr(response, "status", None)
            if http_status is None:
                http_status = getattr(response, "code", None)
            if http_status is None:
                http_status = 200
            content_type = str(response.headers.get("Content-Type", "")).casefold()
            if "text/event-stream" not in content_type:
                raw_bytes = read_response(response, read_timeout=read_timeout, cancel_event=cancel_event,
                                          on_progress=counted)
                raw = raw_bytes.decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw)
                except (ValueError, TypeError):
                    diag = {
                        "mode": "non_stream_fallback",
                        "status": http_status,
                        "content_type": content_type or "unknown",
                        "finish_reason": "",
                        "top_keys": [],
                        "content_len": 0,
                        "reasoning_len": 0,
                        "error_message": "",
                        "preview": redact_secrets(raw),
                    }
                    raise LLMEmptyResponse(format_empty_response_message(diag), diag) from None
                text = _extract_json_text(data, protocol)
                err_msg = _extract_error_message(data)
                if err_msg or not text:
                    diag = inspect_response_diagnostics(
                        data, protocol, mode="non_stream_fallback", status=http_status,
                        content_type=content_type or "application/json", raw_preview=raw,
                    )
                    raise LLMEmptyResponse(format_empty_response_message(diag), diag)
                return text, False
            buffer = b""
            data_lines: list[bytes] = []
            text_parts: list[str] = []
            reasoning_parts: list[str] = []
            top_keys: set[str] = set()
            finish_reason = ""
            last_preview = ""
            stream_started = time.monotonic()
            terminated = False
            def _make_sse_diagnostics(*, error_message: str = "") -> dict[str, Any]:
                content_joined = "".join(text_parts).strip()
                reasoning_joined = "".join(reasoning_parts)
                return {
                    "mode": "sse",
                    "status": http_status,
                    "content_type": content_type or "text/event-stream",
                    "finish_reason": finish_reason,
                    "top_keys": sorted(top_keys),
                    "content_len": len(content_joined),
                    "reasoning_len": len(reasoning_joined),
                    "error_message": redact_secrets(error_message) if error_message else "",
                    "preview": redact_secrets(error_message or last_preview),
                }
            def _process_data_payload(data: str) -> tuple[bool, bool]:
                """Process one SSE data payload. Returns (should_return, is_terminal)."""
                nonlocal finish_reason, last_preview, terminated
                stripped = data.strip()
                if not stripped:
                    return False, False
                if stripped == "[DONE]":
                    terminated = True
                    return True, True
                try:
                    event = json.loads(data)
                except (ValueError, TypeError):
                    last_preview = data
                    return False, False
                if isinstance(event, dict):
                    for key in event.keys():
                        if len(top_keys) < 20:
                            top_keys.add(str(key))
                    last_preview = data
                info = _event_info(event, protocol)
                if info["error_message"]:
                    diag = _make_sse_diagnostics(error_message=info["error_message"])
                    _logger.warning("LLM SSE error event: %s", diag)
                    raise LLMEmptyResponse(format_empty_response_message(diag), diag)
                if info["finish_reason"]:
                    finish_reason = info["finish_reason"]
                if info["reasoning_delta"]:
                    reasoning_parts.append(info["reasoning_delta"])
                if info["delta_text"]:
                    text_parts.append(info["delta_text"])
                    if on_delta:
                        on_delta(info["delta_text"], len("".join(text_parts)))
                if info["terminal"]:
                    terminated = True
                    return True, True
                return False, False
            def report_wait(_waited: float) -> None:
                if on_wait:
                    on_wait(time.monotonic() - started)
            for chunk in _response_chunks(response, read_timeout=read_timeout, cancel_event=cancel_event,
                                          on_progress=counted, on_wait=report_wait):
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    line = line.rstrip(b"\r")
                    if not line:
                        if data_lines:
                            data = b"\n".join(data_lines).decode("utf-8")
                            data_lines.clear()
                            should_return, _ = _process_data_payload(data)
                            if should_return:
                                final_text = "".join(text_parts).strip()
                                if not final_text:
                                    diag = _make_sse_diagnostics()
                                    _logger.warning("LLM SSE empty text: %s", diag)
                                    raise LLMEmptyResponse(format_empty_response_message(diag), diag)
                                return final_text, True
                        continue
                    if line.startswith(b":"):
                        continue
                    if line.startswith(b"data:"):
                        data_lines.append(line[5:].lstrip())
                now = time.monotonic()
                if on_wait and now - last_wait >= 1:
                    on_wait(now - stream_started)
                    last_wait = now
            if buffer.strip():
                trailing = buffer.rstrip(b"\r")
                if trailing.startswith(b"data:"):
                    data_lines.append(trailing[5:].lstrip())
            if data_lines:
                data = b"\n".join(data_lines).decode("utf-8")
                data_lines.clear()
                _process_data_payload(data)
            if terminated:
                final_text = "".join(text_parts).strip()
                if not final_text:
                    diag = _make_sse_diagnostics()
                    _logger.warning("LLM SSE empty text: %s", diag)
                    raise LLMEmptyResponse(format_empty_response_message(diag), diag)
                return final_text, True
            if not text_parts and (reasoning_parts or finish_reason == "length"):
                diag = _make_sse_diagnostics()
                _logger.warning("LLM SSE ended with reasoning only: %s", diag)
                raise LLMEmptyResponse(format_empty_response_message(diag), diag)
            raise LLMStreamIncomplete("SSE ended without a terminal event")
    raise RuntimeError("unreachable")


def _extract_json_text(response: dict[str, Any], protocol: str) -> str:
    if not isinstance(response, dict):
        return ""
    if protocol == "anthropic_messages":
        blocks = response.get("content", [])
        if isinstance(blocks, str):
            return blocks.strip()
        if isinstance(blocks, list):
            return "".join(str(block.get("text") or "") for block in blocks
                           if isinstance(block, dict) and block.get("type") == "text").strip()
        return ""
    if protocol == "gemini":
        try:
            parts = response["candidates"][0]["content"]["parts"]
            if isinstance(parts, list):
                return "".join(str(p.get("text") or "") for p in parts
                               if isinstance(p, dict) and p.get("thought") is not True).strip()
            return str(parts).strip()
        except (KeyError, IndexError, TypeError, AttributeError):
            return ""
    try:
        choices = response.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            choice = choices[0]
            msg = choice.get("message")
            if isinstance(msg, dict):
                text = _extract_content_text(msg.get("content"))
                if text.strip():
                    return text.strip()
            if isinstance(choice.get("text"), str) and choice["text"].strip():
                return choice["text"].strip()
        output_text = response.get("output_text")
        if output_text:
            text = _extract_content_text(output_text)
            if text.strip():
                return text.strip()
        output = response.get("output")
        if isinstance(output, list):
            parts: list[str] = []
            for item in output:
                if isinstance(item, dict):
                    parts.append(_extract_content_text(item.get("content")))
            joined = "".join(parts).strip()
            if joined:
                return joined
        return ""
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
