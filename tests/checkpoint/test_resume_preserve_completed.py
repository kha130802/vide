from __future__ import annotations

from src.checkpoint.resume import prepare_resume, should_skip_chapter


def test_resume_preserves_completed_chapter_exactly():
    completed = {"chapter_index": 1, "status": "completed", "word_count": 1702, "body": "completed text"}
    state = {
        "status": "paused_checkpoint",
        "checkpoint": {
            "last_completed_chapter": 1,
            "total_chapters": 3,
            "reason_code": "network_error",
            "reason_message": "Mất kết nối; tiến độ đã được lưu.",
            "resume_from": {"stage": "write_chapter", "chapter_index": 2},
            "open_config_ui": True,
            "failed_capability_group": "llm",
        },
        "chapters": [completed, {"chapter_index": 2, "status": "writing", "word_count": 0, "body": ""}],
    }
    resumed = prepare_resume(state)
    assert resumed["status"] == "generating"
    assert "resume_from" not in resumed
    assert resumed["checkpoint"]["resume_from"] == {"stage": "write_chapter", "chapter_index": 2}
    assert resumed["chapters"][0] == completed
    assert resumed["chapters"][0] is not completed
    assert should_skip_chapter(resumed["chapters"][0]) is True
    assert state["status"] == "paused_checkpoint"
