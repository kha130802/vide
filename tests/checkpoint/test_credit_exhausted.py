from __future__ import annotations

from src.checkpoint.apply import create_checkpoint
from src.runtime.provider_client.errors import CreditExhaustedError


def test_credit_exhaustion_creates_pause_checkpoint():
    updated = create_checkpoint(
        {"status": "generating", "chapters": []}, error=CreditExhaustedError(),
        chapter_index=4, chapter_count=10, failed_capability_group="tts",
    )
    checkpoint = updated["checkpoint"]
    assert updated["status"] == "paused_checkpoint"
    assert checkpoint["reason_code"] == "credit_exhausted"
    assert checkpoint["last_completed_chapter"] == 3
    assert checkpoint["total_chapters"] == 10
    assert checkpoint["resume_from"] == {"stage": "write_chapter", "chapter_index": 4}
    assert checkpoint["open_config_ui"] is True
    assert checkpoint["failed_capability_group"] == "tts"
