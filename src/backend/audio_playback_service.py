"""Windows MCI playback controls for repeatable, windowless audio playback."""
from __future__ import annotations

from pathlib import Path
import threading

_MCI_ALIAS = "vide_desktop_voice"
_MCI_LOCK = threading.RLock()
_MCI_OPEN = False
_MCI_PATH = ""
_MCI_MODE = "stopped"


def _mci_send(command: str) -> int:
    """Send one MCI command and return its status code."""
    import ctypes

    send = ctypes.windll.winmm.mciSendStringW
    send.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
    send.restype = ctypes.c_uint
    return int(send(command, None, 0, None))


def _mci_query(command: str) -> str:
    import ctypes

    buffer = ctypes.create_unicode_buffer(128)
    send = ctypes.windll.winmm.mciSendStringW
    send.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
    send.restype = ctypes.c_uint
    code = int(send(command, buffer, len(buffer), None))
    if code:
        return "stopped"
    return buffer.value.strip().lower()


def _mci_error(code: int) -> str:
    """Map MCI failures to safe, actionable UI text."""
    if code in (263, 276):
        return "Windows không có codec/trình phát cần thiết cho định dạng voice này."
    if code in (275, 277):
        return "Windows không mở được tệp voice; hãy kiểm tra codec và tệp voice."
    return "Windows không phát được voice; kiểm tra codec, thiết bị âm thanh và âm lượng."


def _close_device() -> None:
    global _MCI_OPEN, _MCI_PATH, _MCI_MODE
    with _MCI_LOCK:
        try:
            if _MCI_OPEN:
                _mci_send(f"stop {_MCI_ALIAS}")
                _mci_send(f"close {_MCI_ALIAS}")
        finally:
            _MCI_OPEN = False
            _MCI_PATH = ""
            _MCI_MODE = "stopped"


def _validated_path(path: str | Path) -> Path:
    if not str(path or "").strip():
        raise RuntimeError("Chưa có đường dẫn tệp voice để phát.")
    try:
        audio_path = Path(path).expanduser().resolve()
        if not audio_path.is_file() or audio_path.stat().st_size <= 0:
            raise RuntimeError("Tệp voice bị thiếu hoặc rỗng; hãy tạo lại voice rồi thử phát.")
    except RuntimeError:
        raise
    except (OSError, TypeError, ValueError):
        raise RuntimeError("Không thể truy cập tệp voice; hãy tạo lại voice.") from None
    if audio_path.suffix.lower() not in {".mp3", ".wav"}:
        raise RuntimeError("Định dạng voice không được hỗ trợ; hãy tạo tệp WAV hoặc MP3.")
    if '"' in str(audio_path):
        raise RuntimeError("Đường dẫn tệp voice không hợp lệ để phát trên Windows.")
    return audio_path


def play_audio_file(path: str | Path) -> str:
    """Start or resume a validated audio file asynchronously via Windows MCI."""
    global _MCI_OPEN, _MCI_PATH, _MCI_MODE
    audio_path = _validated_path(path)
    canonical = str(audio_path)
    with _MCI_LOCK:
        try:
            if _MCI_OPEN and _MCI_PATH == canonical:
                mode = _mci_query(f"status {_MCI_ALIAS} mode")
                if mode == "paused":
                    result = _mci_send(f"resume {_MCI_ALIAS}")
                elif mode == "playing":
                    # A repeated Play command is treated as resume/idempotent; the
                    # UI's pause action explicitly requests pause.
                    result = 0
                else:
                    _mci_send(f"seek {_MCI_ALIAS} to start")
                    result = _mci_send(f"play {_MCI_ALIAS}")
                if result:
                    raise RuntimeError(_mci_error(result))
                _MCI_MODE = "playing"
                return canonical
            # Always close/reset the previous alias before binding a new path.
            # The RLock keeps this sequence atomic against pause/resume/stop calls.
            try:
                _close_device()
            finally:
                _MCI_OPEN, _MCI_PATH, _MCI_MODE = False, "", "stopped"
            kind = "mpegvideo" if audio_path.suffix.lower() == ".mp3" else "waveaudio"
            result = _mci_send(f'open "{audio_path}" type {kind} alias {_MCI_ALIAS}')
            if result:
                raise RuntimeError(_mci_error(result))
            _MCI_OPEN, _MCI_PATH = True, canonical
            result = _mci_send(f"play {_MCI_ALIAS}")
            if result:
                _close_device()
                raise RuntimeError(_mci_error(result))
            _MCI_MODE = "playing"
            return canonical
        except RuntimeError:
            raise
        except Exception:
            _close_device()
            raise RuntimeError("Không khởi chạy được trình phát Windows; kiểm tra codec và thiết bị âm thanh.") from None


def pause_audio() -> str:
    """Pause current playback; return actual MCI state."""
    global _MCI_MODE
    with _MCI_LOCK:
        if not _MCI_OPEN:
            return "stopped"
        try:
            mode = _mci_query(f"status {_MCI_ALIAS} mode")
            if mode == "playing":
                code = _mci_send(f"pause {_MCI_ALIAS}")
                if code:
                    raise RuntimeError(_mci_error(code))
                _MCI_MODE = "paused"
            elif mode == "paused":
                _MCI_MODE = "paused"
            else:
                _MCI_MODE = "stopped"
            return _MCI_MODE
        except RuntimeError:
            raise
        except Exception:
            raise RuntimeError("Không tạm dừng được voice trên Windows.") from None


def resume_audio() -> str:
    """Resume a paused device, or report stopped when no file is active."""
    global _MCI_MODE
    with _MCI_LOCK:
        if not _MCI_OPEN:
            return "stopped"
        try:
            mode = _mci_query(f"status {_MCI_ALIAS} mode")
            if mode == "paused":
                code = _mci_send(f"resume {_MCI_ALIAS}")
                if code:
                    raise RuntimeError(_mci_error(code))
                _MCI_MODE = "playing"
            elif mode == "playing":
                _MCI_MODE = "playing"
            else:
                _MCI_MODE = "stopped"
            return _MCI_MODE
        except RuntimeError:
            raise
        except Exception:
            raise RuntimeError("Không tiếp tục phát được voice trên Windows.") from None


def stop_audio() -> str:
    """Stop and close the current MCI device; safe to call repeatedly."""
    with _MCI_LOCK:
        try:
            _close_device()
            return "stopped"
        except Exception:
            _close_device()
            raise RuntimeError("Không dừng được voice trên Windows.") from None


def get_playback_state() -> str:
    """Return the current backend state, reconciling natural end-of-file."""
    global _MCI_MODE
    with _MCI_LOCK:
        if not _MCI_OPEN:
            return "stopped"
        try:
            mode = _mci_query(f"status {_MCI_ALIAS} mode")
            if mode in {"playing", "paused"}:
                _MCI_MODE = mode
                return mode
            _MCI_MODE = "stopped"
            return "stopped"
        except Exception:
            return _MCI_MODE
