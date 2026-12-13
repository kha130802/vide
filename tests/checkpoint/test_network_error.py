from __future__ import annotations

from src.checkpoint.apply import create_checkpoint
from src.runtime.provider_client.errors import NetworkError


def test_network_error_creates_pause_checkpoint():
    updated = create_checkpoint(
        {"status": "generating", "chapters": []}, error=NetworkError(),
        chapter_index=4, chapter_count=10, failed_capability_group="image_video",
    )
    checkpoint = updated["checkpoint"]
    assert updated["status"] == "paused_checkpoint"
    assert checkpoint["reason_code"] == "network_error"
    assert checkpoint["last_completed_chapter"] == 3
    assert checkpoint["total_chapters"] == 10
    assert checkpoint["resume_from"] == {"stage": "write_chapter", "chapter_index": 4}
    assert checkpoint["open_config_ui"] is True
    assert checkpoint["failed_capability_group"] == "image_video"
