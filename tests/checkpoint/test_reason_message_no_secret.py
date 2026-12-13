from __future__ import annotations

from src.checkpoint.apply import create_checkpoint


class VendorFailure(Exception):
    status_code = 429

    def __init__(self):
        super().__init__("sensitive provider detail")


def test_reason_message_uses_safe_localized_template_not_exception_text():
    updated = create_checkpoint(
        {"status": "generating", "chapters": []}, error=VendorFailure(),
        chapter_index=1, chapter_count=1, failed_capability_group="llm",
    )
    checkpoint = updated["checkpoint"]
    assert checkpoint["reason_message"].startswith("Đã gặp giới hạn truy cập")
    assert "sensitive provider detail" not in checkpoint["reason_message"]
    assert "env:" not in checkpoint["reason_message"]
    assert "secretstore:" not in checkpoint["reason_message"]


def test_invalid_chapter_bounds_rejected():
    import pytest
    from src.checkpoint.schema import CheckpointValidationError
    from src.runtime.provider_client.errors import NetworkError

    with pytest.raises(CheckpointValidationError):
        create_checkpoint(
            {"status": "generating", "chapters": []}, error=NetworkError(),
            chapter_index=0, chapter_count=1, failed_capability_group="llm",
        )
