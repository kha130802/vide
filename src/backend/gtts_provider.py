"""Small, bounded gTTS adapter for desktop voice previews."""
from __future__ import annotations

import importlib.util
import io
from pathlib import Path
from typing import Any

# Keep the supported set intentionally small and aligned with common gTTS codes.
SUPPORTED_LANGUAGES = {
    "vi": "Tiếng Việt",
    "en": "English",
    "fr": "Français",
    "ja": "日本語",
    "ko": "한국어",
    "zh-CN": "中文（普通话）",
    "es": "Español",
    "de": "Deutsch",
}
REQUEST_TIMEOUT_SECONDS = 15
MAX_PREVIEW_CHARACTERS = 1200


def synthesize_preview(text: str, *, language: str = "vi", output_path: str | Path) -> dict[str, Any]:
    """Create an MP3 preview; errors are sanitized and suitable for Step 2 UI."""
    clean_text = str(text or "").strip()
    if not clean_text:
        raise RuntimeError("Bước 2: chưa có văn bản để tạo voice.")
    if len(clean_text) > MAX_PREVIEW_CHARACTERS:
        clean_text = clean_text[:MAX_PREVIEW_CHARACTERS]
    if language not in SUPPORTED_LANGUAGES:
        raise RuntimeError("Bước 2: ngôn ngữ TTS không được hỗ trợ.")
    if importlib.util.find_spec("gtts") is None:
        raise RuntimeError("Bước 2: thiếu thư viện gTTS; hãy cài gTTS rồi khởi động lại ứng dụng.")

    try:
        from gtts import gTTS
        audio = io.BytesIO()
        gTTS(text=clean_text, lang=language, timeout=REQUEST_TIMEOUT_SECONDS).write_to_fp(audio)
        content = audio.getvalue()
        if not content:
            raise ValueError
        target = Path(output_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        if not target.is_file() or target.stat().st_size <= 0:
            raise OSError("empty audio output")
    except RuntimeError as exc:
        if str(exc).startswith("Bước 2:"):
            raise
        raise RuntimeError("Bước 2: không tạo được voice; kiểm tra văn bản và ngôn ngữ đã chọn.") from None
    except Exception as exc:
        # gTTS can report network and service failures through several exception
        # types; never forward raw exception text (it may contain request data).
        failure_hint = (type(exc).__name__ + " " + str(exc)).lower()
        if isinstance(exc, TimeoutError) or any(marker in failure_hint for marker in ("timeout", "timed out", "read timed out")):
            raise RuntimeError("Bước 2: kết nối gTTS hết thời gian chờ; thử lại khi mạng ổn định.") from None
        if isinstance(exc, (OSError, ConnectionError)) or any(
            marker in failure_hint for marker in ("request", "connection", "network", "connect")
        ):
            raise RuntimeError("Bước 2: không kết nối được gTTS; hãy kiểm tra kết nối mạng.") from None
        raise RuntimeError("Bước 2: gTTS không tạo được voice; thử lại hoặc chọn ngôn ngữ khác.") from None

    return {"audio_path": str(target), "language": language, "characters": len(clean_text)}
