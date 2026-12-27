# Map sâu: `src/backend/llm_transport.py` (776 dòng)

Quay lại [CODEBASE_MAP.md](../CODEBASE_MAP.md). Chỉ đọc lát cắt dòng cần sửa.

## 1. Exception & bảo mật (L20–L76)
- `is_native_urlopen()`: phát hiện `urllib.request.urlopen` có đang bị monkeypatch bởi test hay không.
- Exceptions: `LLMCancelled`, `LLMConnectTimeout`, `LLMReadTimeout(waited)`, `LLMStreamIncomplete`, `LLMHTTPError(code, body)`, `LLMEmptyResponse(message, diagnostics)`.
- `redact_secrets(value, token, max_length=200)`: che `Bearer`, `sk-*`, `eyJ*`, `AIza*`, `api_key`, `authorization`.

## 2. Chẩn đoán phản hồi rỗng/lỗi (L79–L222)
- `_extract_error_message`, `_extract_content_text`, `_extract_reasoning_text`
- `inspect_response_diagnostics`: hỗ trợ `anthropic_messages`, `gemini`, `openai_chat_completions`; đếm riêng `content_len` và `reasoning_len`.
- `format_empty_response_message`: cảnh báo rõ khi model ăn hết token vào suy luận (`finish_reason=length`, `reasoning_len > 0`, `content_len == 0`).

## 3. Transport split timeout & đọc hủy được (L225–L368)
- `_open_request`: tạo `SplitHTTPConnection`/`SplitHTTPSConnection` (timeout riêng cho connect và socket read, áp lại read timeout sau handshake); khi `urlopen` bị patch thì tôn trọng test double.
- `_response_chunks`, `read_response`: poll readability để kiểm tra `cancel_event` và tính `idle read_timeout`; timeout/OSError của buffered reader là terminal và đóng response ngay.
- `request_json`: **chỉ** retry lỗi connect hoặc HTTP 429; **không** retry sau khi đã nhận headers hoặc `LLMReadTimeout`.

## 4. SSE streaming & trích text (L371–L776)
- `_event_info`, `_event_text`: parse SSE event cho `anthropic_messages` (`content_block_delta`, `message_delta`, `message_stop`), `gemini` (tách `thought=True`), và OpenAI (`choices[].delta`/`response.output_text.delta`).
- `request_text` (L468–L729): trả `(text, used_streaming)`; fallback non-stream 1 lần nếu server báo không hỗ trợ SSE (`404/405/406/415/422` hoặc `400` nhắc `stream`/`sse`) — **không** nuốt lỗi `400` liên quan `reasoning_effort`/`thinkingbudget`/`effort`. Nếu SSE đóng mà thiếu terminal event (`[DONE]`/`finish_reason`/`message_stop`) thì raise `LLMStreamIncomplete`.
- `_extract_json_text` (L732–L776): trích text từ JSON non-stream của cả 3 protocol (kể cả `output_text` / `output` của Responses API).
