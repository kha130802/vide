"""Checkpoint contract validation and safe failure message generation."""
from __future__ import annotations

from typing import Any, Mapping

CAPABILITY_GROUPS = ("llm", "image_video", "tts", "assistant_chat")
REASON_CODES = {"http_429", "credit_exhausted", "network_error"}


class CheckpointValidationError(ValueError):
    pass


_SAFE_MESSAGES = {
    "http_429": "Đã gặp giới hạn truy cập khi xử lý chương {chapter_index}/{chapter_count}. Tiến độ đã được lưu; vui lòng kiểm tra cấu hình API rồi chạy tiếp.",
    "credit_exhausted": "Tài khoản API đã hết hạn mức sử dụng khi xử lý chương {chapter_index}/{chapter_count}. Tiến độ đã được lưu; vui lòng kiểm tra cấu hình rồi chạy tiếp.",
    "network_error": "Mất kết nối mạng khi xử lý chương {chapter_index}/{chapter_count}. Tiến độ đã được lưu; vui lòng kiểm tra kết nối rồi chạy tiếp.",
}


def safe_reason_message(reason_code: str, chapter_index: int, chapter_count: int) -> str:
    if reason_code not in _SAFE_MESSAGES:
        raise CheckpointValidationError("Unsupported checkpoint reason")
    return _SAFE_MESSAGES[reason_code].format(chapter_index=chapter_index, chapter_count=chapter_count)


def validate_checkpoint(checkpoint: Any) -> dict[str, Any]:
    if not isinstance(checkpoint, Mapping):
        raise CheckpointValidationError("checkpoint must be an object")
    required = {"last_completed_chapter", "total_chapters", "reason_code", "reason_message", "resume_from", "open_config_ui"}
    allowed = required | {"failed_capability_group"}
    if required - checkpoint.keys() or checkpoint.keys() - allowed:
        raise CheckpointValidationError("checkpoint fields do not match contract")
    last_done, total = checkpoint["last_completed_chapter"], checkpoint["total_chapters"]
    if isinstance(last_done, bool) or not isinstance(last_done, int) or last_done < 0:
        raise CheckpointValidationError("last_completed_chapter must be >= 0")
    if isinstance(total, bool) or not isinstance(total, int) or total < 1 or last_done >= total:
        raise CheckpointValidationError("total_chapters must be positive and exceed last_completed_chapter")
    if checkpoint["reason_code"] not in REASON_CODES:
        raise CheckpointValidationError("unsupported checkpoint reason_code")
    if not isinstance(checkpoint["reason_message"], str):
        raise CheckpointValidationError("reason_message must be a string")
    if not isinstance(checkpoint["open_config_ui"], bool):
        raise CheckpointValidationError("open_config_ui must be boolean")
    group = checkpoint.get("failed_capability_group")
    if group is not None and group not in CAPABILITY_GROUPS:
        raise CheckpointValidationError("failed_capability_group is unsupported")
    resume = checkpoint["resume_from"]
    if not isinstance(resume, Mapping) or set(resume) != {"stage", "chapter_index"}:
        raise CheckpointValidationError("resume_from must contain stage and chapter_index")
    index = resume["chapter_index"]
    if isinstance(index, bool) or not isinstance(index, int) or index < 1:
        raise CheckpointValidationError("resume_from.chapter_index must be >= 1")
    if resume["stage"] != "write_chapter":
        raise CheckpointValidationError("resume_from.stage must be write_chapter")
    return dict(checkpoint)
