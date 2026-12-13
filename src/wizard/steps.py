"""Business logic for wizard steps 1–2; user input remains data, not instructions."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

MIN_CHAPTER_WORDS = 1501
VOICE_PREVIEW_DURATION_SECONDS = 30


class WizardValidationError(ValueError):
    """Invalid input for wizard steps 1–2."""


def _valid_chapter_count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise WizardValidationError("chapter_count must be an integer >= 1")
    return value


def _normalize_topic(value: Any) -> str:
    if not isinstance(value, str):
        raise WizardValidationError("topic must be a string")
    result = value.strip()
    if not result:
        raise WizardValidationError("topic must not be empty")
    return result


def normalize_genres(values: Sequence[Any]) -> list[str]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise WizardValidationError("genres must be a sequence of strings")
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            raise WizardValidationError("each genre must be a string")
        trimmed = value.strip()
        if not trimmed:
            raise WizardValidationError("genre must contain at least one non-whitespace character")
        key = trimmed.casefold()
        if key not in seen:
            result.append(trimmed)
            seen.add(key)
    return result


def create_wizard_state(
    *, topic: str = "", genres: Sequence[str] = (), chapter_count: int = 1, current_step: int = 1
) -> dict[str, Any]:
    if isinstance(current_step, bool) or current_step not in (1, 2):
        raise WizardValidationError("current_step must be 1 or 2 for TASK-03")
    normalized_topic = topic.strip() if isinstance(topic, str) else topic
    if not isinstance(normalized_topic, str):
        raise WizardValidationError("topic must be a string")
    return {
        "current_step": current_step,
        "topic": normalized_topic,
        "genres": normalize_genres(genres),
        "chapter_count": _valid_chapter_count(chapter_count),
        "min_chapter_words": MIN_CHAPTER_WORDS,
        "media_format": None,
        "voice": {
            "voice_id": None,
            "gender": None,
            "style": None,
            "preview_accepted": False,
            "preview_duration_seconds": VOICE_PREVIEW_DURATION_SECONDS,
            "preview_asset_id": None,
        },
    }


def set_topic(project_state: dict[str, Any], story_bible: dict[str, Any], topic: str) -> str:
    normalized = _normalize_topic(topic)
    _ensure_wizard(project_state)
    project_state["wizard"]["topic"] = normalized
    story_bible["topic"] = normalized
    project_state["status"] = "wizard"
    return normalized


def select_genres(
    project_state: dict[str, Any], story_bible: dict[str, Any], genres: Sequence[str]
) -> list[str]:
    selected = normalize_genres(genres)
    _ensure_wizard(project_state)
    project_state["wizard"]["genres"] = selected
    story_bible["genres"] = list(selected)
    project_state["wizard"]["current_step"] = 2
    project_state["status"] = "wizard"
    return list(selected)


def add_genre(project_state: dict[str, Any], story_bible: dict[str, Any], genre: str) -> bool:
    if not isinstance(genre, str):
        raise WizardValidationError("genre must be a string")
    candidate = genre.strip()
    if not candidate:
        raise WizardValidationError("genre must contain at least one non-whitespace character")
    _ensure_wizard(project_state)
    existing = normalize_genres(project_state["wizard"].get("genres", []))
    keys = {item.casefold() for item in existing}
    if candidate.casefold() in keys:
        project_state["wizard"]["genres"] = existing
        story_bible["genres"] = list(existing)
        return False
    existing.append(candidate)
    project_state["wizard"]["genres"] = existing
    story_bible["genres"] = list(existing)
    project_state["wizard"]["current_step"] = 2
    project_state["status"] = "wizard"
    return True


def set_chapter_count(project_state: dict[str, Any], chapter_count: Any) -> int:
    count = _valid_chapter_count(chapter_count)
    _ensure_wizard(project_state)
    project_state["wizard"]["chapter_count"] = count
    project_state["wizard"]["current_step"] = 2
    project_state["status"] = "wizard"
    project_state.setdefault("checkpoint", {})["total_chapters"] = count
    return count


def begin_generate(project_state: dict[str, Any]) -> dict[str, Any]:
    _ensure_wizard(project_state)
    count = _valid_chapter_count(project_state["wizard"].get("chapter_count"))
    project_state.setdefault("checkpoint", {})["total_chapters"] = count
    project_state["status"] = "generating"
    return project_state


def can_continue_from_step1(project_state: Mapping[str, Any]) -> bool:
    wizard = project_state.get("wizard", {})
    topic = wizard.get("topic")
    return isinstance(topic, str) and bool(topic.strip())


def _ensure_wizard(project_state: dict[str, Any]) -> None:
    if not isinstance(project_state, dict):
        raise WizardValidationError("project_state must be an object")
    wizard = project_state.get("wizard")
    if not isinstance(wizard, dict):
        wizard = create_wizard_state()
        project_state["wizard"] = wizard
    wizard.setdefault("min_chapter_words", MIN_CHAPTER_WORDS)
    wizard.setdefault("media_format", None)
    wizard.setdefault("voice", create_wizard_state()["voice"])
    wizard.setdefault("genres", [])
    wizard.setdefault("chapter_count", 1)
    wizard.setdefault("topic", "")
    wizard.setdefault("current_step", 1)
    project_state.setdefault("checkpoint", {})


def atomic_write_json(path: str | os.PathLike[str], value: Mapping[str, Any]) -> None:
    """Atomically serialize wizard artifacts via a sibling temporary file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=target.parent,
            prefix=f".{target.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = stream.name
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
