"""Wizard step-5 channel entry and prerequisite gate."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...publish.channels.manager import ChannelValidationError, add_channel


class Step5TransitionError(ValueError):
    """Wizard prerequisites for entering social-channel step are not met."""


def add_channel_from_form(project_state: dict[str, Any], form: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a form payload and append it to project_state.channels."""
    return add_channel(project_state, form)


def step5_prerequisites_met(project_state: Mapping[str, Any]) -> bool:
    """Return whether spec §5.5 prerequisite fields are all valid."""
    wizard = project_state.get("wizard")
    if not isinstance(wizard, Mapping):
        return False
    topic = wizard.get("topic")
    genres = wizard.get("genres")
    chapter_count = wizard.get("chapter_count")
    min_words = wizard.get("min_chapter_words")
    media_format = wizard.get("media_format")
    voice = wizard.get("voice")
    if not isinstance(topic, str) or not topic.strip():
        return False
    if not isinstance(genres, list) or not genres:
        return False
    if any(not isinstance(genre, str) or not genre.strip() for genre in genres):
        return False
    if isinstance(chapter_count, bool) or not isinstance(chapter_count, int) or chapter_count < 1:
        return False
    if isinstance(min_words, bool) or not isinstance(min_words, int) or min_words < 1501:
        return False
    if media_format not in {"video_ai", "audio_static_image"}:
        return False
    if not isinstance(voice, Mapping):
        return False
    voice_id, gender = voice.get("voice_id"), voice.get("gender")
    if not isinstance(voice_id, str) or not voice_id.strip():
        return False
    if gender not in {"male", "female", "other"}:
        return False
    return voice.get("preview_accepted") is True


def continue_to_step5(project_state: dict[str, Any]) -> int:
    """Set current_step=5 only when all required wizard prerequisites pass."""
    if not isinstance(project_state, dict):
        raise Step5TransitionError("project_state must be an object")
    if not isinstance(project_state.get("wizard"), dict):
        raise Step5TransitionError("project_state.wizard must be an object")
    wizard = project_state["wizard"]
    if wizard.get("current_step") != 4:
        raise Step5TransitionError("wizard must be at step 4 before continuing")
    if not step5_prerequisites_met(project_state):
        raise Step5TransitionError("step 5 prerequisites are not met")
    wizard["current_step"] = 5
    project_state["status"] = "wizard"
    return 5


__all__ = [
    "ChannelValidationError",
    "Step5TransitionError",
    "add_channel_from_form",
    "continue_to_step5",
    "step5_prerequisites_met",
]
