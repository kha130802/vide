"""Wizard step 3 state transitions for media format."""
from __future__ import annotations

from typing import Any


VALID_MEDIA_FORMATS = frozenset({"video_ai", "audio_static_image"})


class MediaFormatError(ValueError):
    """Invalid media selection or wizard transition."""


def choose_media_format(project_state: dict[str, Any], media_format: str) -> str:
    """Validate selection and persist it in wizard while remaining on step 3."""
    if not isinstance(project_state, dict):
        raise MediaFormatError("project_state must be an object")
    if media_format not in VALID_MEDIA_FORMATS:
        raise MediaFormatError("media_format must be video_ai or audio_static_image")
    wizard = project_state.get("wizard")
    if not isinstance(wizard, dict):
        raise MediaFormatError("project_state.wizard must be an object")
    if wizard.get("current_step") != 3:
        raise MediaFormatError("media format can only be selected at wizard step 3")
    wizard["media_format"] = media_format
    project_state["status"] = "wizard"
    return media_format


def enter_step4(project_state: dict[str, Any]) -> int:
    """Advance to step 4 only after a valid non-null format has been selected."""
    if not isinstance(project_state, dict) or not isinstance(project_state.get("wizard"), dict):
        raise MediaFormatError("project_state.wizard must be an object")
    wizard = project_state["wizard"]
    if wizard.get("current_step") != 3:
        raise MediaFormatError("wizard must be at step 3 to enter step 4")
    if wizard.get("media_format") not in VALID_MEDIA_FORMATS:
        raise MediaFormatError("choose media_format before entering step 4")
    wizard["current_step"] = 4
    project_state["status"] = "awaiting_voice_preview"
    return 4
