from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from src.agents.memory.atomic_bible import atomic_write_story_bible
from src.agents.memory.update import MemoryUpdateError, build_hard_facts, update_story_bible
from src.backend.creative_support_service import analyze_consistency_review
from src.backend.audio_generation_service import _parse_memory_updates


def bible():
    return {
        "schema_version": "1.0.0",
        "project_id": "project-1",
        "topic": "adventure",
        "genres": ["fantasy"],
        "world_laws": ["magic has a cost"],
        "characters": [
            {
                "character_id": "hero",
                "name": "Hero",
                "appearance": "short hair",
                "outfit": "blue coat",
                "personality": "curious",
                "appearance_lock_prompt": "consistent hero design",
                "milestones": [{"chapter_index": 1, "note": "found a map"}],
            }
        ],
        "plot_summaries": [
            {"chapter_index": 1, "word_count": 1600, "summary": "Map found", "updated_at": "2026-12-01T00:00:00Z", "stale": False}
        ],
        "continuity_notes": ["Map is torn"],
    }


def complete_chapter(index=2, count=1700, status="completed"):
    return {"chapter_index": index, "word_count": count, "status": status, "body": "Rendered chapter text"}


def test_upserts_exactly_one_summary_with_matching_count_and_stale_false():
    story = bible()
    story["plot_summaries"].append(
        {"chapter_index": 2, "word_count": 999, "summary": "Old", "updated_at": "2026-12-02T00:00:00Z", "stale": True}
    )
    story["plot_summaries"].append(
        {"chapter_index": 2, "word_count": 1000, "summary": "Duplicate", "updated_at": "2026-12-02T00:00:00Z", "stale": True}
    )
    result = update_story_bible(story, complete_chapter(2, 1700), summary="Chapter two summary", updated_at="2026-12-03T10:00:00Z")
    found = [item for item in result["plot_summaries"] if item["chapter_index"] == 2]
    assert found == [{
        "chapter_index": 2,
        "word_count": 1700,
        "summary": "Chapter two summary",
        "updated_at": "2026-12-03T10:00:00Z",
        "stale": False,
    }]


def test_repeat_call_is_idempotent_and_keeps_single_summary():
    story = bible()
    update_story_bible(story, complete_chapter(2), summary="Summary", updated_at="2026-12-03T10:00:00Z")
    update_story_bible(story, complete_chapter(2), summary="Updated", updated_at="2026-12-03T11:00:00Z")
    assert len([item for item in story["plot_summaries"] if item["chapter_index"] == 2]) == 1
    assert next(item for item in story["plot_summaries"] if item["chapter_index"] == 2)["summary"] == "Updated"


def test_character_milestones_include_chapter_and_preserve_prior_milestones():
    story = bible()
    update_story_bible(
        story,
        complete_chapter(2),
        summary="Summary",
        character_updates=[{"character_id": "hero", "milestone_note": "entered the city"}],
    )
    assert story["characters"][0]["milestones"] == [
        {"chapter_index": 1, "note": "found a map"},
        {"chapter_index": 2, "note": "entered the city"},
    ]


def test_ineligible_chapter_is_noop_and_does_not_mutate_bible():
    for chapter in [
        complete_chapter(2, 1700, "writing"),
        complete_chapter(2, 1500, "completed"),
        complete_chapter(2, 1500, "failed_short"),
        complete_chapter(2, 1700, "failed"),
    ]:
        story = bible()
        before = json.dumps(story, sort_keys=True)
        assert update_story_bible(story, chapter, summary="ignored") is story
        assert json.dumps(story, sort_keys=True) == before


def test_resume_update_preserves_earlier_bible_data():
    story = bible()
    old_summaries = json.loads(json.dumps(story["plot_summaries"]))
    old_characters = json.loads(json.dumps(story["characters"]))
    old_world = list(story["world_laws"])
    old_notes = list(story["continuity_notes"])
    update_story_bible(
        story,
        complete_chapter(4),
        summary="Chapter four summary",
        world_law_updates=["portals close at dawn"],
        continuity_updates=["the map now belongs to Hero"],
    )
    assert story["plot_summaries"][0] == old_summaries[0]
    assert story["characters"] == old_characters
    assert story["world_laws"][: len(old_world)] == old_world
    assert story["continuity_notes"][: len(old_notes)] == old_notes


def test_invalid_milestone_is_rejected_without_mutating_original():
    story = bible()
    before = json.dumps(story, sort_keys=True)
    with pytest.raises(MemoryUpdateError):
        update_story_bible(
            story,
            complete_chapter(2),
            summary="Summary",
            character_updates=[{"character_id": "hero", "milestones": [{"chapter_index": 0, "note": "bad"}]}],
        )
    assert json.dumps(story, sort_keys=True) == before


def test_legacy_bible_without_new_fields_upgrades_compatibly_and_preserves_locked_facts():
    story = bible()
    story["characters"][0].update({"gender": "female", "pronouns": "cô"})
    story["locked_props"] = [{"name": "thẻ", "details": "mã 08431", "state": "nguyên", "location": "túi"}]
    update_story_bible(
        story, complete_chapter(2), summary="Tiếp tục.",
        character_updates=[{"character_id": "hero", "milestone_note": "đến ga"}],
        locked_prop_updates=[{"name": "thẻ", "state": "ướt"}],
        timeline_update={"time_of_day": "sáng", "timestamp_label": "08 giờ 10"},
    )
    assert story["characters"][0]["gender"] == "female"
    assert story["characters"][0]["pronouns"] == "cô"
    assert story["locked_props"][0]["details"] == "mã 08431"
    assert story["locked_props"][0]["state"] == "ướt"
    assert story["last_timestamp"] == "08 giờ 10"
    assert story["hooks"] == {"unresolved": [], "resolved": []}


def test_hard_facts_are_compact_and_include_only_latest_three_summaries_and_open_hooks():
    story = bible()
    story["plot_summaries"] = [
        {"chapter_index": index, "summary": f"chương {index}"} for index in range(1, 6)
    ]
    story["hooks"] = {"unresolved": ["cánh cửa"], "resolved": ["bản đồ"]}
    facts = build_hard_facts(story)
    assert [item["chapter_index"] for item in facts["recent_summaries"]] == [3, 4, 5]
    assert facts["hooks"] == {"unresolved": ["cánh cửa"]}


def test_locked_fact_checks_catch_clear_pronoun_timeline_and_prop_mismatches():
    story = bible()
    story["characters"][0].update({"name": "điều phối viên", "gender": "female", "pronouns": "cô"})
    story["last_timestamp"] = "sáng, 08 giờ 10"
    story["locked_props"] = [{"name": "thẻ", "details": "mã 08431"}]
    draft = "Anh điều phối viên bước vào. Lúc 22 giờ 20, người đó cầm thẻ mã 91340."
    result = analyze_consistency_review(draft, story_bible=story)
    categories = {note["category"] for note in result["notes"]}
    assert {"locked_pronoun", "timeline_reversal", "locked_prop"} <= categories
    assert result["rewrite_required"] is True


def test_supernatural_anomaly_is_not_a_locked_fact_failure():
    story = bible()
    story["last_timestamp"] = "22 giờ 20"
    result = analyze_consistency_review("Cửa hé ra dù niêm phong còn nguyên.", story_bible=story)
    assert result["verdict"] == "PASS"


def test_subagent_pass_memory_updates_parse_and_missing_field_is_safe(caplog):
    payload = {
        "verdict": "PASS",
        "memory_updates": {
            "characters": [{"name_or_role": "điều phối viên", "gender": "female", "pronouns": "cô", "status": "alive", "last_seen_chapter": 2}],
            "timeline": {"chapter_index": 2, "time_of_day": "đêm", "timestamp_label": "22 giờ 20"},
            "locked_props": [{"name": "thẻ", "details": "mã 08431", "state": "ướt", "location": "túi"}],
            "hooks": {"unresolved": ["ai gửi thư"], "resolved": ["tín hiệu radio"]},
        },
    }
    extracted = _parse_memory_updates(json.dumps(payload, ensure_ascii=False), chapter_index=2)
    assert extracted == payload["memory_updates"]
    assert _parse_memory_updates('{"verdict":"PASS"}', chapter_index=2) is None
    assert "omitted chapter memory_updates" in caplog.text


def test_atomic_replace_failure_preserves_target_and_memory_update_is_transactional(monkeypatch):
    from src.agents.memory import atomic_bible
    import tempfile

    target = Path("story_bible.json")
    stored = []

    class TempStream(io.StringIO):
        name = "temp-story-bible"

        def fileno(self):
            return 7

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            stored.append(self.getvalue())
            self.close()

    monkeypatch.setattr(Path, "mkdir", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", lambda **_kwargs: TempStream())
    monkeypatch.setattr("src.agents.memory.atomic_bible.os.fsync", lambda _fd: None)
    monkeypatch.setattr("src.agents.memory.atomic_bible.os.replace", lambda *_args: (_ for _ in ()).throw(OSError("replace failed")))
    story = bible()
    before = json.dumps(story, sort_keys=True)
    with pytest.raises(OSError, match="replace failed"):
        update_story_bible(story, complete_chapter(2), summary="New", path=str(target))
    assert json.dumps(story, sort_keys=True) == before
    assert json.loads(stored[0])["plot_summaries"][-1]["summary"] == "New"
