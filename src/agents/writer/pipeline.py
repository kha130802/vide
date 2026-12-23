"""Writer orchestration for sequential chapter generation and safe stopping."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, Mapping

from ..wordcount import MIN_CHAPTER_WORD_COUNT, count_words
from ...backend.creative_support_service import (
    ANTI_SLOP_RULES,
    CHAPTER_TARGET_WORD_MAX,
    CHAPTER_TARGET_WORD_MIN,
    CRAFT_RULES,
    GENRE_VOICE_SAMPLE_NOTE,
    PACING_MODES_RULES,
    VOICE_SAMPLE,
    VOICE_SAMPLE_NOTE,
    analyze_consistency_review,
    analyze_summary,
    build_creative_guidance,
    sanitize_tts_text,
)
from .atomic_state import atomic_write_project_state
from .expand import EXPANSION_PROMPT_RULES, expand_chapter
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
    consistency_review: Callable[[str, Mapping[str, Any]], Mapping[str, Any]] | None = None,
    summary_enabled: bool = False,
    summary_for_review: Callable[[str, Mapping[str, Any]], str] | None = None,
    state_path: str | None = None,
    writer_rules: str = "",
    expander_rules: str = EXPANSION_PROMPT_RULES,
    genre_profile: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if isinstance(chapter_index, bool) or not isinstance(chapter_index, int) or chapter_index < 1:
        raise ValueError("chapter_index must be an integer >= 1")
    chapters = project_state.setdefault("chapters", [])
    existing = next((item for item in chapters if item.get("chapter_index") == chapter_index), None)
    if existing is not None and existing.get("status") == "completed":
        return existing
    bible_snapshot = _read_story_bible(story_bible)
    if genre_profile is None:
        candidate_profile = story_bible.get("_genre_profile")
        genre_profile = candidate_profile if isinstance(candidate_profile, Mapping) else None
    writer_outline = outline
    length_rules = (
        "MỤC TIÊU ĐỘ DÀI & BEAT (KPI đặt tại outline_pacing):\n"
        f"- Đi hết 5–6 cảnh (beat) từ outline_pacing (~350–450 chữ/cảnh); khoảng mục tiêu mềm {CHAPTER_TARGET_WORD_MIN}–{CHAPTER_TARGET_WORD_MAX} chữ/chương.\n"
        "- Ưu tiên chặt chẽ hơn đủ chữ; đi hết beat thì dừng gọn tại cliffhanger, không độn chữ suông."
    )
    common_rules = "\n\n".join((
        length_rules,
        CRAFT_RULES,
        PACING_MODES_RULES,
        ANTI_SLOP_RULES,
        VOICE_SAMPLE_NOTE + "\n" + VOICE_SAMPLE,
    ))
    if isinstance(outline, Mapping):
        active_arc = outline.get("active_arc")
        resolved_arcs = outline.get("resolved_arcs")
        arc_lines: list[str] = []
        if isinstance(active_arc, str) and active_arc.strip():
            arc_lines.append(f"Vụ/tuyến đang mở (active_arc): {active_arc.strip()}")
        if isinstance(resolved_arcs, (list, tuple)):
            closed = [str(item).strip() for item in resolved_arcs if str(item).strip()]
            if closed:
                arc_lines.append(
                    "Vụ/tuyến đã kết thúc (resolved_arcs — chỉ nhắc lại như dữ kiện lịch sử, không điều tra lại): "
                    + "; ".join(closed)
                )
        if arc_lines:
            common_rules += "\n\n" + "\n".join(arc_lines)
    if writer_rules:
        common_rules += "\n\n" + writer_rules
    effective_expander_rules = expander_rules
    if isinstance(genre_profile, Mapping):
        writer_profile_rules = "\n".join((
            "HỒ SƠ THỂ LOẠI — GIỌNG VÀ NHỊP:\n" + str(genre_profile.get("tone_and_pacing", "")),
            GENRE_VOICE_SAMPLE_NOTE + "\n" + str(genre_profile.get("voice_sample", "")),
            "SÁO NGỮ CẦN TRÁNH:\n" + "; ".join(str(item) for item in genre_profile.get("forbidden_cliches", [])),
        ))
        common_rules += "\n\n" + writer_profile_rules
        effective_expander_rules += "\n\n" + writer_profile_rules
    if isinstance(outline, Mapping):
        writer_outline = {**outline, "writer_rules": common_rules, "expander_rules": effective_expander_rules}
    else:
        writer_outline = {"chapter_outline": outline, "writer_rules": common_rules, "expander_rules": effective_expander_rules}
    body = writer(chapter_index, writer_outline, bible_snapshot)
    if not isinstance(body, str):
        raise ValueError("writer must return chapter text")
    body = sanitize_tts_text(body)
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
    try:
        expand_chapter(chapter, bible_snapshot, expander, prompt_rules=effective_expander_rules)
    except Exception as exc:
        project_state.setdefault("checkpoint", {})["reason_code"] = "chapter_too_short"
        project_state["status"] = "failed"
        if state_path is not None:
            atomic_write_project_state(state_path, project_state)
        chapter["status"] = "failed"
        raise ChapterGenerationError(f"chapter expansion failed: {exc}") from exc
    if chapter["status"] == "failed_short":
        project_state.setdefault("checkpoint", {})["reason_code"] = "chapter_too_short"
        project_state["status"] = "failed"
        if state_path is not None:
            atomic_write_project_state(state_path, project_state)
        raise ChapterGenerationError(
            "chapter_too_short: " + str(chapter.get("failure_reason") or "minimum word count not reached")
        )
    if chapter["word_count"] < MIN_CHAPTER_WORD_COUNT:
        raise ChapterGenerationError(
            f"chapter_too_short: {chapter['word_count']} words after {chapter.get('expand_attempts', 0)} attempts"
        )
    # Order: review the final expanded draft first, then create the chapter summary.
    reviewed = deepcopy(chapter)
    if consistency_review is not None:
        reviewed["consistency_review"] = dict(
            consistency_review(chapter["body"], bible_snapshot)
        )
    if summary_enabled or summary_for_review is not None:
        review_summary = (summary_for_review(chapter["body"], bible_snapshot)
                          if summary_for_review else analyze_summary(chapter["body"])["summary"])
        if review_summary:
            reviewed["summary"] = review_summary
    if state_path is not None:
        atomic_write_project_state(state_path, project_state)
    if consistency_review is not None or summary_enabled or summary_for_review is not None:
        return reviewed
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
    outline_enabled: bool = False,
    consistency_enabled: bool = False,
    summary_enabled: bool = False,
    state_path: str | None = None,
    genre_profile: Mapping[str, Any] | None = None,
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
        chapter_outline = outline_for(index)
        active_genre_profile = genre_profile
        if active_genre_profile is None and isinstance(story_bible, Mapping):
            candidate_profile = story_bible.get("_genre_profile")
            active_genre_profile = candidate_profile if isinstance(candidate_profile, Mapping) else None
        chapter_active_arc = chapter_outline.get("active_arc") if isinstance(chapter_outline, Mapping) else None
        chapter_resolved_arcs = chapter_outline.get("resolved_arcs") if isinstance(chapter_outline, Mapping) else None
        planned_beats = None
        if outline_enabled:
            outline_support = build_creative_guidance(
                chapter_outline, outline_enabled=True, context_enabled=False,
                psychology_enabled=False, consistency_enabled=False, summary_enabled=False,
                story_bible=story_bible, chapter_index=index, genre_profile=active_genre_profile,
                chapter_count=chapter_count, total_chapters=chapter_count,
                arc_chapter_index=(chapter_outline.get("arc_chapter_index") if isinstance(chapter_outline, Mapping) else None),
                arc_total_chapters=(chapter_outline.get("arc_total_chapters") if isinstance(chapter_outline, Mapping) else None),
                active_arc=chapter_active_arc, resolved_arcs=chapter_resolved_arcs,
            )["agents"][0]
            planned_beats = outline_support.get("beats")
            if isinstance(chapter_outline, Mapping):
                chapter_outline = {**chapter_outline, "creative_support": outline_support}
            else:
                chapter_outline = {"chapter_outline": chapter_outline, "creative_support": outline_support}
        chapter = generate_chapter(
            project_state, story_bible, index, chapter_outline, writer, expander,
            consistency_review=(
                (lambda body, bible_snapshot: analyze_consistency_review(
                    body,
                    summary=" ".join(
                        str(item.get("summary", "")) for item in bible_snapshot.get("plot_summaries", [])
                        if isinstance(item, Mapping)
                    ),
                    story_bible=bible_snapshot,
                    genre_profile=active_genre_profile,
                    planned_beats=planned_beats,
                    resolved_arcs=chapter_resolved_arcs,
                )) if consistency_enabled else None
            ),
            summary_enabled=summary_enabled,
            summary_for_review=(
                (lambda body, _bible_snapshot: analyze_summary(
                    body, active_arc=chapter_active_arc, resolved_arcs=chapter_resolved_arcs,
                )["summary"]) if summary_enabled else None
            ),
            state_path=state_path,
            genre_profile=active_genre_profile,
            writer_rules=(
                "HỒ SƠ THỂ LOẠI — GIỌNG VÀ NHỊP:\n" + str(active_genre_profile.get("tone_and_pacing", "")) + "\n"
                + GENRE_VOICE_SAMPLE_NOTE + "\n" + str(active_genre_profile.get("voice_sample", "")) + "\n"
                "SÁO NGỮ CẦN TRÁNH:\n" + "; ".join(str(item) for item in active_genre_profile.get("forbidden_cliches", []))
            ) if isinstance(active_genre_profile, Mapping) else "",
        )
        if memory_update is not None:
            memory_update(chapter, story_bible)
        completed.append(chapter)
    return completed


def assert_media_or_publish_allowed(project_state: Mapping[str, Any], action: str) -> None:
    require_target_chapters_ready(project_state.get("chapters", []), action)
