from __future__ import annotations

from src.checkpoint.apply import create_checkpoint
from src.runtime.provider_client.errors import RateLimitError


def test_http_429_creates_contract_checkpoint():
    state = {"status": "generating", "chapters": []}
    updated = create_checkpoint(
        state, error=RateLimitError(), chapter_index=4, chapter_count=10,
        failed_capability_group="llm",
    )
    assert updated["status"] == "paused_checkpoint"
    assert updated["checkpoint"] == {
        "last_completed_chapter": 3,
        "total_chapters": 10,
        "reason_code": "http_429",
        "reason_message": "Đã gặp giới hạn truy cập khi xử lý chương 4/10. Tiến độ đã được lưu; vui lòng kiểm tra cấu hình API rồi chạy tiếp.",
        "resume_from": {"stage": "write_chapter", "chapter_index": 4},
        "open_config_ui": True,
        "failed_capability_group": "llm",
    }


def test_first_chapter_checkpoint_uses_zero_last_completed():
    updated = create_checkpoint(
        {"status": "generating", "chapters": []}, error=RateLimitError(),
        chapter_index=1, chapter_count=2, failed_capability_group="assistant_chat",
    )
    assert updated["checkpoint"]["last_completed_chapter"] == 0
    assert updated["checkpoint"]["resume_from"]["chapter_index"] == 1
