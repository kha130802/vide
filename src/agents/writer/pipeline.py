"""Writer orchestration for sequential chapter generation and safe stopping."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, Mapping

from ..wordcount import MIN_CHAPTER_WORD_COUNT, count_words
from .atomic_state import atomic_write_project_state
from .expand import expand_chapter
from .guard import require_target_chapters_ready


class ChapterGenerationError(RuntimeError):
    """Pipeline stopped because a chapter could not meet minimum length."""


def _read_story_bible(story_bible: Mapping[str, Any]) -> dict[str, Any]:
    # Explicitly snapshot canonical story fields before invoking writer callbacks.
    return {
        "topic": deepcopy(story_bible.get("topic")),
        "genres": deepcopy(story_bible.get("genres", [])),
        "world_laws": deepcopy(story_bible.get("world_laws", [])),
        "characters": deepcopy(story_bible.get("characters", [])),
        "plot_summaries": deepcopy(story_bible.get("plot_summaries", [])),
        "continuity_notes": deepcopy(story_bible.get("continuity_notes", [])),
    }


def generate_chapter(
    project_state: dict[str, Any],
    story_bible: Mapping[str, Any],
    chapter_index: int,
    outline: Any,
    writer: Callable[[int, Any, Mapping[str, Any]], str],
    expander: Callable[[str, Mapping[str, Any], int], str],
    *,
    state_path: str | None = None,
) -> dict[str, Any]:
    if isinstance(chapter_index, bool) or not isinstance(chapter_index, int) or chapter_index < 1:
        raise ValueError("chapter_index must be an integer >= 1")
    chapters = project_state.setdefault("chapters", [])
    existing = next((item for item in chapters if item.get("chapter_index") == chapter_index), None)
    if existing is not None and existing.get("status") == "completed":
        return existing
    bible_snapshot = _read_story_bible(story_bible)
    body = writer(chapter_index, outline, bible_snapshot)
    if not isinstance(body, str):
        raise ValueError("writer must return chapter text")
    chapter = existing if existing is not None else {
        "chapter_index": chapter_index,
        "word_count": 0,
        "status": "writing",
        "body": body,
        "expand_attempts": 0,
        "stale": False,
        "needs_recheck": False,
        "asset_ids": [],
        "stale_asset_ids": [],
    }
    chapter.update(body=body, word_count=count_words(body), status="writing", expand_attempts=0)
    if existing is None:
        chapters.append(chapter)
    expand_chapter(chapter, bible_snapshot, expander)
    if chapter["status"] == "failed_short":
        project_state.setdefault("checkpoint", {})["reason_code"] = "chapter_too_short"
        project_state["status"] = "failed"
        if state_path is not None:
            atomic_write_project_state(state_path, project_state)
        raise ChapterGenerationError("chapter_too_short")
    if chapter["word_count"] < MIN_CHAPTER_WORD_COUNT:
        raise ChapterGenerationError("chapter_too_short")
    if state_path is not None:
        atomic_write_project_state(state_path, project_state)
    return chapter


def write_chapters_in_order(
    project_state: dict[str, Any],
    story_bible: Mapping[str, Any],
    chapter_count: int,
    outline_for: Callable[[int], Any],
    writer: Callable[[int, Any, Mapping[str, Any]], str],
    expander: Callable[[str, Mapping[str, Any], int], str],
    memory_update: Callable[[dict[str, Any], Mapping[str, Any]], None] | None = None,
    *,
    state_path: str | None = None,
) -> list[dict[str, Any]]:
    completed: list[dict[str, Any]] = []
    chapters = project_state.setdefault("chapters", [])
    for index in range(1, chapter_count + 1):
        previous = next((item for item in chapters if item.get("chapter_index") == index), None)
        if previous is not None and previous.get("status") == "completed":
            completed.append(previous)
            continue
        # Refresh story-bible snapshot on every chapter so chapter n+1 reads
        # the current continuity/memory data after chapter n's successful update.
        chapter = generate_chapter(
            project_state, story_bible, index, outline_for(index), writer, expander, state_path=state_path
        )
        if memory_update is not None:
            memory_update(chapter, story_bible)
        completed.append(chapter)
    return completed


def assert_media_or_publish_allowed(project_state: Mapping[str, Any], action: str) -> None:
    require_target_chapters_ready(project_state.get("chapters", []), action)
