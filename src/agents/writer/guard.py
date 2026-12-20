"""Guard media actions while any target chapter is incomplete or too short."""
from __future__ import annotations

from typing import Any, Iterable

from ..wordcount import MIN_CHAPTER_WORD_COUNT


def target_chapters_ready(chapters: Iterable[dict[str, Any]]) -> bool:
    items = list(chapters)
    if not items:
        return False
    return all(
        chapter.get("status") == "completed"
        and isinstance(chapter.get("word_count"), int)
        and not isinstance(chapter.get("word_count"), bool)
        and chapter["word_count"] >= MIN_CHAPTER_WORD_COUNT
        for chapter in items
    )


def require_target_chapters_ready(chapters: Iterable[dict[str, Any]], action: str) -> None:
    if action not in {"tts_full", "video_gen", "publish"}:
        raise ValueError("unsupported guarded action")
    if not target_chapters_ready(chapters):
        raise ChapterTooShortError("chapter_too_short")


class ChapterTooShortError(RuntimeError):
    """Raised when media or publishing is requested with a short chapter."""
