"""Update the story bible after a chapter is successfully completed.

All story/user-provided strings are treated as data. This module has no prompt
construction or model invocation path; summary extraction is supplied by caller.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Mapping

from .atomic_bible import atomic_write_story_bible

MIN_CHAPTER_WORD_COUNT = 1501


class MemoryUpdateError(ValueError):
    """A chapter or memory payload violates the story-bible update contract."""


def _validate_chapter(chapter: Mapping[str, Any]) -> bool:
    status = chapter.get("status")
    count = chapter.get("word_count")
    if status != "completed":
        return False
    if isinstance(count, bool) or not isinstance(count, int) or count < MIN_CHAPTER_WORD_COUNT:
        return False
    index = chapter.get("chapter_index")
    if isinstance(index, bool) or not isinstance(index, int) or index < 1:
        raise MemoryUpdateError("chapter_index must be an integer >= 1")
    if not isinstance(chapter.get("body"), str):
        raise MemoryUpdateError("completed chapter body must be text")
    return True


def _validate_bible_shape(bible: Mapping[str, Any]) -> None:
    required = {
        "schema_version", "project_id", "topic", "genres", "world_laws",
        "characters", "plot_summaries", "continuity_notes",
    }
    missing = required.difference(bible)
    if missing:
        raise MemoryUpdateError("story_bible is missing required fields")
    if bible.get("schema_version") != "1.0.0":
        raise MemoryUpdateError("unsupported story_bible schema_version")
    if not isinstance(bible.get("world_laws"), list) or not all(isinstance(x, str) for x in bible["world_laws"]):
        raise MemoryUpdateError("world_laws must be a list of strings")
    if not isinstance(bible.get("continuity_notes"), list) or not all(isinstance(x, str) for x in bible["continuity_notes"]):
        raise MemoryUpdateError("continuity_notes must be a list of strings")
    if not isinstance(bible.get("characters"), list) or not isinstance(bible.get("plot_summaries"), list):
        raise MemoryUpdateError("characters and plot_summaries must be lists")


def update_story_bible(
    story_bible: dict[str, Any],
    chapter: Mapping[str, Any],
    *,
    summary: str,
    character_updates: list[Mapping[str, Any]] | None = None,
    world_law_updates: list[str] | None = None,
    continuity_updates: list[str] | None = None,
    timeline_update: Mapping[str, Any] | None = None,
    locked_prop_updates: list[Mapping[str, Any]] | None = None,
    hook_updates: Mapping[str, list[Any]] | None = None,
    updated_at: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    """Upsert a completed chapter's memory while preserving prior bible data.

    Returns the updated bible. Ineligible chapters are a no-op and do not mutate
    or persist the bible. `summary` and all updates are payload data only.
    """
    if not isinstance(story_bible, dict):
        raise MemoryUpdateError("story_bible must be an object")
    if not _validate_chapter(chapter):
        return story_bible
    if not isinstance(summary, str):
        raise MemoryUpdateError("summary must be text")

    candidate = deepcopy(story_bible)
    _validate_bible_shape(candidate)
    chapter_index = chapter["chapter_index"]
    word_count = chapter["word_count"]
    timestamp = updated_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    # Contract date-time: reject malformed supplied timestamps rather than
    # storing an invalid artifact.
    try:
        datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        raise MemoryUpdateError("updated_at must be an ISO-8601 date-time") from None

    summaries = candidate["plot_summaries"]
    matching = [i for i, item in enumerate(summaries) if item.get("chapter_index") == chapter_index]
    replacement = {
        "chapter_index": chapter_index,
        "word_count": word_count,
        "summary": summary,
        "updated_at": timestamp,
        "stale": False,
    }
    if matching:
        first = matching[0]
        summaries[first] = replacement
        candidate["plot_summaries"] = [
            item for i, item in enumerate(summaries) if i == first or item.get("chapter_index") != chapter_index
        ]
    else:
        summaries.append(replacement)

    _upsert_characters(candidate["characters"], character_updates or [], chapter_index)
    _upsert_timeline(candidate, timeline_update, chapter_index)
    _upsert_locked_props(candidate, locked_prop_updates or [])
    _upsert_hooks(candidate, hook_updates or {})
    _append_unique(candidate["world_laws"], world_law_updates or [])
    _append_unique(candidate["continuity_notes"], continuity_updates or [])
    _validate_bible_shape(candidate)
    if path is not None:
        # Persist the fully built copy first. A write/replace failure leaves both
        # the existing file and caller-owned mapping unchanged.
        atomic_write_story_bible(path, candidate)
    story_bible.clear()
    story_bible.update(candidate)
    return story_bible


def _upsert_characters(
    existing: list[dict[str, Any]], updates: list[Mapping[str, Any]], chapter_index: int
) -> None:
    by_id: dict[str, dict[str, Any]] = {}
    for character in existing:
        if not isinstance(character, dict) or not isinstance(character.get("character_id"), str):
            raise MemoryUpdateError("existing character must have character_id")
        by_id[character["character_id"]] = character
    for incoming in updates:
        if not isinstance(incoming, Mapping):
            raise MemoryUpdateError("character update must be an object")
        character_id = incoming.get("character_id")
        if not isinstance(character_id, str) or not character_id.strip():
            raise MemoryUpdateError("character_id must be non-empty")
        if character_id not in by_id:
            character = {
                "character_id": character_id,
                "name": str(incoming.get("name", incoming.get("name_or_role", character_id))),
                "appearance": str(incoming.get("appearance", "")),
                "outfit": str(incoming.get("outfit", "")),
                "personality": str(incoming.get("personality", "")),
                "appearance_lock_prompt": str(incoming.get("appearance_lock_prompt", "")),
                "milestones": [],
            }
            for optional in ("reference_asset_id", "seed", "gender", "pronouns", "status", "last_seen_chapter"):
                if optional in incoming:
                    character[optional] = incoming[optional]
            existing.append(character)
            by_id[character_id] = character
        else:
            character = by_id[character_id]
            for field in ("name", "name_or_role", "appearance", "outfit", "personality", "appearance_lock_prompt", "reference_asset_id", "seed", "gender", "pronouns", "status", "last_seen_chapter"):
                if field in incoming:
                    target_field = "name" if field == "name_or_role" else field
                    character[target_field] = incoming[field]
        milestones = character.setdefault("milestones", [])
        for milestone in incoming.get("milestones", []):
            _append_milestone(milestones, milestone)
        note = incoming.get("milestone_note")
        if note is not None:
            _append_milestone(milestones, {"chapter_index": chapter_index, "note": note})


def build_hard_facts(story_bible: Mapping[str, Any], *, recent_chapters: int = 3) -> dict[str, Any]:
    """Return compact locked canon plus summaries from the latest chapters."""
    summaries = story_bible.get("plot_summaries", [])
    recent = sorted(
        (item for item in summaries if isinstance(item, Mapping)),
        key=lambda item: int(item.get("chapter_index", 0) or 0),
    )[-max(1, min(3, recent_chapters)):]
    hooks = story_bible.get("hooks", {})
    return {
        "characters": [
            {key: item[key] for key in ("name", "name_or_role", "gender", "pronouns", "status") if key in item}
            for item in story_bible.get("characters", []) if isinstance(item, Mapping)
        ] if isinstance(story_bible.get("characters", []), list) else [],
        "last_timestamp": story_bible.get("last_timestamp", ""),
        "locked_props": story_bible.get("locked_props", []),
        "hooks": {"unresolved": hooks.get("unresolved", [])} if isinstance(hooks, Mapping) else {"unresolved": []},
        "recent_summaries": recent,
    }


def _upsert_timeline(candidate: dict[str, Any], update: Mapping[str, Any] | None, chapter_index: int) -> None:
    timeline = candidate.setdefault("timeline", [])
    if not isinstance(timeline, list):
        raise MemoryUpdateError("timeline must be a list")
    if update is None:
        return
    if not isinstance(update, Mapping):
        raise MemoryUpdateError("timeline_update must be an object")
    entry = {"chapter_index": chapter_index}
    for key in ("time_of_day", "timestamp_label"):
        if key in update and update[key] is not None:
            if not isinstance(update[key], str):
                raise MemoryUpdateError(f"{key} must be text")
            entry[key] = update[key]
    timeline[:] = [item for item in timeline if not isinstance(item, Mapping) or item.get("chapter_index") != chapter_index]
    timeline.append(entry)
    candidate["last_timestamp"] = update.get("timestamp_label", candidate.get("last_timestamp", ""))


def _upsert_locked_props(candidate: dict[str, Any], updates: list[Mapping[str, Any]]) -> None:
    props = candidate.setdefault("locked_props", [])
    if not isinstance(props, list):
        raise MemoryUpdateError("locked_props must be a list")
    by_name = {str(item.get("name", "")).casefold(): item for item in props if isinstance(item, dict)}
    for incoming in updates:
        if not isinstance(incoming, Mapping) or not isinstance(incoming.get("name"), str) or not incoming["name"].strip():
            raise MemoryUpdateError("locked prop requires a name")
        key = incoming["name"].casefold()
        target = by_name.get(key)
        if target is None:
            target = {"name": incoming["name"], "details": "", "state": "", "location": ""}
            props.append(target)
            by_name[key] = target
        for field in ("details", "state", "location"):
            if field in incoming and incoming[field] is not None:
                target[field] = incoming[field]


def _upsert_hooks(candidate: dict[str, Any], updates: Mapping[str, list[Any]]) -> None:
    hooks = candidate.setdefault("hooks", {"unresolved": [], "resolved": []})
    if not isinstance(hooks, dict):
        raise MemoryUpdateError("hooks must be an object")
    hooks.setdefault("unresolved", [])
    hooks.setdefault("resolved", [])
    for key in ("unresolved", "resolved"):
        incoming = updates.get(key, [])
        if not isinstance(incoming, list):
            raise MemoryUpdateError(f"hooks.{key} must be a list")
        _append_unique(hooks[key], incoming)
    resolved = {str(item) for item in hooks["resolved"]}
    hooks["unresolved"][:] = [item for item in hooks["unresolved"] if str(item) not in resolved]


def _append_milestone(milestones: list[dict[str, Any]], milestone: Mapping[str, Any]) -> None:
    if not isinstance(milestone, Mapping):
        raise MemoryUpdateError("milestone must be an object")
    index, note = milestone.get("chapter_index"), milestone.get("note")
    if isinstance(index, bool) or not isinstance(index, int) or index < 1 or not isinstance(note, str):
        raise MemoryUpdateError("milestone requires chapter_index >= 1 and a text note")
    entry = {"chapter_index": index, "note": note}
    if entry not in milestones:
        milestones.append(entry)


def _append_unique(target: list[str], incoming: list[str]) -> None:
    for item in incoming:
        if not isinstance(item, str):
            raise MemoryUpdateError("memory notes and world laws must be text")
        if item not in target:
            target.append(item)
