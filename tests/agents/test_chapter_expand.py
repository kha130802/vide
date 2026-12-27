from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from src.agents.wordcount import count_words
from src.agents.writer.atomic_state import atomic_write_project_state
from src.agents.writer.expand import ExpansionRejectedError, expand_chapter
from src.agents.writer.guard import ChapterTooShortError
from src.backend.creative_support_service import analyze_consistency_review
from src.agents.writer.pipeline import (
    ChapterGenerationError,
    assert_media_or_publish_allowed,
    generate_chapter,
    write_chapters_in_order,
)


def body_with_words(count: int, prefix: str = "token") -> str:
    return " ".join(f"{prefix}{index}" for index in range(count))


def chapter(body: str, index: int = 1, status: str = "writing"):
    return {
        "chapter_index": index,
        "word_count": count_words(body),
        "status": status,
        "body": body,
        "expand_attempts": 0,
        "stale": False,
        "needs_recheck": False,
        "asset_ids": [],
        "stale_asset_ids": [],
    }


def test_unicode_whitespace_word_count_excludes_no_body_tokens():
    assert count_words("\tMột\u00a0hai\n ba  ") == 3
    assert count_words("  \n ") == 0


def test_1200_words_expand_to_completed_at_threshold():
    item = chapter(body_with_words(1200))
    calls = []

    def expand(previous, bible, attempt):
        calls.append((bible["topic"], attempt))
        return body_with_words(1501, "new")

    result = expand_chapter(item, {"topic": "fiction"}, expand)
    assert result["word_count"] == 1501
    assert result["status"] == "completed"
    assert result["expand_attempts"] == 1
    assert calls == [("fiction", 1)]


def test_exactly_1500_still_expands():
    item = chapter(body_with_words(1500))
    calls = []

    def expand(previous, _bible, attempt):
        calls.append(attempt)
        return body_with_words(1501, "added")

    result = expand_chapter(item, {}, expand)
    assert calls == [1]
    assert result["status"] == "completed"
    assert result["word_count"] == 1501


def test_1501_completes_without_expand():
    item = chapter(body_with_words(1501))
    result = expand_chapter(item, {}, lambda *_args: pytest.fail("expand must not be called"))
    assert result["status"] == "completed"
    assert result["expand_attempts"] == 0


def test_expand_api_failure_is_reported_as_expansion_error_not_short_chapter():
    item = chapter(body_with_words(139))

    def fail_api(_previous, _bible, _attempt):
        raise RuntimeError("provider timeout containing secret must not leak")

    with pytest.raises(RuntimeError, match="timeout") as exc:
        expand_chapter(item, {}, fail_api)
    assert item["status"] == "failed"
    assert item["expand_attempts"] == 1
    assert "secret" not in str(exc.value)
    assert "need at least" not in str(exc.value).lower()


def test_expansion_rules_ask_for_subplots_dialogue_and_concrete_details():
    from src.agents.writer.expand import EXPANSION_PROMPT_RULES
    assert "diễn biến phụ" in EXPANSION_PROMPT_RULES
    assert "thoại có mục đích" in EXPANSION_PROMPT_RULES
    assert "chi tiết cụ thể" in EXPANSION_PROMPT_RULES
    assert "1501" in EXPANSION_PROMPT_RULES


def test_three_failed_expands_mark_failed_short_and_stop_pipeline():
    project = {"status": "generating", "chapters": [], "checkpoint": {}}
    attempted = []
    memory_updates = []

    def writer(index, outline, bible):
        assert bible["topic"] == "topic"
        assert bible["genres"] == ["fantasy"]
        assert bible["world_laws"] == ["law"]
        return body_with_words(1200)

    def expander(previous, _bible, attempt):
        attempted.append(attempt)
        # Each pass grows but never reaches the mandatory threshold.
        return body_with_words(1200 + attempt * 10, f"pass{attempt}")

    with pytest.raises(ChapterGenerationError, match="chapter_too_short"):
        write_chapters_in_order(
            project,
            {"topic": "topic", "genres": ["fantasy"], "world_laws": ["law"], "characters": []},
            2,
            lambda _index: {"outline": "user data"},
            writer,
            expander,
            lambda *_args: memory_updates.append(True),
        )
    assert attempted == [1, 2, 3]
    assert project["chapters"][0]["status"] == "failed_short"
    assert project["chapters"][0]["expand_attempts"] == 3
    assert project["checkpoint"]["reason_code"] == "chapter_too_short"
    assert project["status"] == "failed"
    assert memory_updates == []
    assert len(project["chapters"]) == 1


def test_writer_pipeline_preserves_expand_api_failure_reason_and_state():
    project = {"status": "generating", "chapters": [], "checkpoint": {}}

    def writer(_index, _outline, _bible):
        return body_with_words(139)

    def expander(_previous, _bible, _attempt):
        raise RuntimeError("provider timeout with secret=do-not-copy")

    with pytest.raises(ChapterGenerationError, match="timeout") as exc:
        generate_chapter(project, {"topic": "story"}, 1, {}, writer, expander)
    assert "do-not-copy" not in str(exc.value)
    assert project["chapters"][0]["status"] == "failed"
    assert project["checkpoint"]["reason_code"] == "chapter_too_short"
    assert project["status"] == "failed"


def test_genre_profile_is_injected_to_writer_outline_and_consistency_review():
    project = {"status": "generating", "chapters": [], "checkpoint": {}}
    profile = {
        "tone_and_pacing": "Nhịp hồi hộp, câu gọn.",
        "chapter_arc": {"single_arc": "Khép một vụ.", "episodic_arcs": "Nối nhiều vụ."},
        "must_have_elements": ["Manh mối cụ thể"],
        "forbidden_cliches": ["Không có lời giải từ trên trời"],
        "voice_sample": "Mẫu giọng của thể loại.",
    }
    captured = {}

    def writer(_index, outline, _bible):
        captured["writer_rules"] = outline["writer_rules"]
        return body_with_words(1501, "draft")

    result = generate_chapter(
        project, {"topic": "story"}, 1, {}, writer,
        lambda previous, _bible, _attempt: previous,
        genre_profile=profile,
        consistency_review=lambda body, bible: analyze_consistency_review(
            body, story_bible=bible,
            genre_profile={"forbidden_cliches": profile["forbidden_cliches"],
                           "must_have_elements": profile["must_have_elements"]},
        ),
    )
    assert "Nhịp hồi hộp, câu gọn." in captured["writer_rules"]
    assert "Mẫu giọng của thể loại." in captured["writer_rules"]
    assert "Không có lời giải từ trên trời" in captured["writer_rules"]
    assert "genre_element" not in {note["category"] for note in result["consistency_review"]["notes"]}


def test_writer_and_expander_receive_shared_rules_without_state_contract_changes():
    project = {"status": "generating", "chapters": [], "checkpoint": {}}
    received = {}

    def writer(_index, outline, _bible):
        received["writer"] = outline
        return body_with_words(1200, "draft")

    def expander(_previous, bible, _attempt):
        received["expander"] = bible.get("_expansion_prompt_rules", "")
        return body_with_words(1501, "expanded")

    result = write_chapters_in_order(
        project, {"topic": "story", "genres": [], "world_laws": [], "characters": []},
        1, lambda _index: {"beats": ["Lan nghe tiếng chuông"]}, writer, expander,
    )
    assert "CRAFT" in received["writer"]["writer_rules"]
    assert "ANTI-SLOP" in received["writer"]["writer_rules"]
    assert "MẪU NHỊP VĂN" in received["writer"]["writer_rules"]
    assert "Không chèn thêm tính từ cảm giác" in received["expander"]
    assert "_expansion_prompt_rules" not in project["chapters"][0]
    assert "writer_rules" not in project["chapters"][0]
    assert "summary" not in result[0]


def test_non_repeating_expansion_required():
    item = chapter("Same sentence. " * 10)
    with pytest.raises(ExpansionRejectedError, match="repeats"):
        expand_chapter(item, {}, lambda *_args: "Same sentence. " * 20)


def test_completed_chapter_is_preserved_and_writer_reads_bible_before_next():
    completed_body = body_with_words(1501, "keep")
    completed = chapter(completed_body, 1, "completed")
    project = {"status": "generating", "chapters": [completed], "checkpoint": {}}
    observed = []

    def writer(index, _outline, bible):
        observed.append((index, bible["topic"], bible["genres"], bible["world_laws"]))
        return body_with_words(1501, "chaptertwo")

    out = write_chapters_in_order(
        project,
        {"topic": "story", "genres": ["drama"], "world_laws": ["world"], "characters": []},
        2,
        lambda index: {"chapter": index},
        writer,
        lambda previous, _bible, _attempt: previous,
    )
    assert project["chapters"][0] is completed
    assert project["chapters"][0]["body"] == completed_body
    assert observed == [(2, "story", ["drama"], ["world"])]
    assert len(out) == 2


def test_chapter_two_review_gets_locked_bible_beats_hook_and_fail_checklist():
    bible = {"topic": "story", "characters": [{"name": "Lan"}], "plot_summaries": []}
    completed_beats = [{"chapter_index": 1, "beats": ["Lan tìm thư"], "completed_chapter_text": "Lan tìm thư."}]
    review = analyze_consistency_review(
        body_with_words(1501, "draft"), story_bible=bible, completed_beats=completed_beats,
        previous_chapter_hook="Lan vừa bước lên tàu.", chapter_index=2, total_chapters=3,
    )
    prompt = review["review_prompt"]
    assert review["reviewed_against"]["story_bible_available"] is True
    assert review["reviewed_against"]["completed_beats_available"] is True
    assert review["reviewed_against"]["previous_chapter_hook_available"] is True
    assert '"name": "Lan"' in prompt and "Lan tìm thư" in prompt
    assert "Lan vừa bước lên tàu." in prompt
    assert "Sai dù chỉ một tên nhân vật hoặc cách xưng hô" in prompt
    assert "Nhảy ngược thời gian" in prompt and "Lặp lại biến cố chính" in prompt
    assert "Bad Ending" in prompt and "-> FAIL" in prompt


def test_missing_continuity_review_inputs_are_fail_closed():
    review = analyze_consistency_review(body_with_words(1501), chapter_index=2, total_chapters=3)
    assert review["verdict"] == "FAIL"
    assert review["rewrite_required"] is True
    assert {note["category"] for note in review["notes"]} >= {"continuity_fail"}


def test_consistency_review_runs_after_expand_before_summary_and_stays_out_of_project_state():
    project = {"status": "generating", "chapters": [], "checkpoint": {}}
    calls = []
    bible = {"topic": "story", "genres": ["drama"], "world_laws": [],
             "characters": [], "plot_summaries": [], "continuity_notes": []}

    def writer(_index, _outline, _bible):
        return body_with_words(1501, "draft") + ". Lan ở lại."

    def expand(previous, _bible, _attempt):
        return previous + " Lan mở cánh cửa."

    chapter = generate_chapter(
        project, bible, 1, {"opening_hook": "Mở thẳng vào cảnh"}, writer, expand,
        consistency_review=lambda body, snapshot: (
            calls.append(("review", body, snapshot["topic"])) or
            {"agent": "consistency_review", "notes": [{"category": "repetition"}]}
        ),
        summary_for_review=lambda body, _snapshot: calls.append(("summary", body)) or "Lan mở cánh cửa.",
    )

    assert [call[0] for call in calls] == ["review", "summary"]
    assert calls[0][1].endswith("Lan ở lại.")  # A sufficiently long chapter is not expanded.
    assert chapter["consistency_review"]["notes"][0]["category"] == "repetition"
    assert chapter["summary"] == "Lan mở cánh cửa."
    assert "consistency_review" not in project["chapters"][0]
    assert "summary" not in project["chapters"][0]


def test_guard_blocks_tts_full_and_publish_until_chapters_complete():

    with pytest.raises(ChapterTooShortError):
        assert_media_or_publish_allowed({"chapters": [chapter(body_with_words(1500))]}, "tts_full")
    with pytest.raises(ChapterTooShortError):
        assert_media_or_publish_allowed({"chapters": [chapter(body_with_words(1501), status="failed_short")]}, "publish")
    assert_media_or_publish_allowed({"chapters": [chapter(body_with_words(1501), status="completed")]}, "publish")


def test_atomic_state_replace_failure_preserves_existing_target(monkeypatch):
    import tempfile

    from src.agents.writer import atomic_state

    captured = []
    target = Path("existing-project-state.json")
    previous = '{"status": "old"}\n'

    class ExistingTargetPath:
        parent = Path(".")
        name = target.name

        def __fspath__(self):
            return str(target)

    def fake_read_text(self, **_kwargs):
        if self == target:
            return previous
        raise AssertionError("unexpected target read")

    monkeypatch.setattr(Path, "read_text", fake_read_text)
    monkeypatch.setattr(Path, "mkdir", lambda *_args, **_kwargs: None)

    class TempFile(io.StringIO):
        name = "temporary-file"

        def fileno(self):
            return 10

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            captured.append(self.getvalue())
            self.close()

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", lambda **_kwargs: TempFile())
    monkeypatch.setattr("src.agents.writer.atomic_state.os.fsync", lambda _fd: None)
    monkeypatch.setattr("src.agents.writer.atomic_state.os.replace", lambda *_args: (_ for _ in ()).throw(OSError("replace failed")))
    with pytest.raises(OSError, match="replace failed"):
        atomic_write_project_state(ExistingTargetPath(), {"status": "new"})
    assert json.loads(previous)["status"] == "old"
    assert json.loads(captured[0])["status"] == "new"
