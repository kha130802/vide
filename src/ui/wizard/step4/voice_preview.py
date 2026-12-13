"""Step 4 state transitions for voice preview and full rendering."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ....agents.tts.voice_preview import require_tts_full_allowed


class VoiceStepError(ValueError):
    """Invalid voice-step input or transition."""


def _step4_state(project_state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(project_state, dict) or not isinstance(project_state.get("wizard"), dict):
        raise VoiceStepError("project_state.wizard must be an object")
    wizard = project_state["wizard"]
    if wizard.get("current_step") != 4:
        raise VoiceStepError("voice settings can only change at wizard step 4")
    voice = wizard.get("voice")
    if not isinstance(voice, dict):
        raise VoiceStepError("wizard.voice must be an object")
    return wizard, voice


def enter_step4(project_state: dict[str, Any]) -> int:
    """Maintain preview-awaiting status when entering step 4."""
    if not isinstance(project_state, dict) or not isinstance(project_state.get("wizard"), dict):
        raise VoiceStepError("project_state.wizard must be an object")
    wizard = project_state["wizard"]
    if wizard.get("current_step") != 4:
        raise VoiceStepError("wizard must be at step 4")
    voice = wizard.get("voice")
    if not isinstance(voice, dict):
        raise VoiceStepError("wizard.voice must be an object")
    if voice.get("preview_accepted") is not True:
        project_state["status"] = "awaiting_voice_preview"
    return 4


def set_voice(
    project_state: dict[str, Any], *, voice_id: str, gender: str, style: str
) -> bool:
    """Set voice properties and invalidate acceptance when any setting changes."""
    _, voice = _step4_state(project_state)
    if not isinstance(voice_id, str) or not voice_id.strip():
        raise VoiceStepError("voice_id must be non-empty")
    if gender not in {"male", "female", "other"}:
        raise VoiceStepError("gender must be male, female, or other")
    if not isinstance(style, str) or not style.strip():
        raise VoiceStepError("style must be non-empty")
    changed = any(voice.get(key) != value for key, value in (
        ("voice_id", voice_id), ("gender", gender), ("style", style)
    ))
    if changed:
        old_asset = voice.get("preview_asset_id")
        if isinstance(old_asset, str) and old_asset.strip():
            chapters = project_state.get("chapters")
            if isinstance(chapters, list):
                first = next(
                    (item for item in chapters if isinstance(item, dict) and item.get("chapter_index") == 1),
                    None,
                )
                if first is not None:
                    stale_assets = first.setdefault("stale_asset_ids", [])
                    if not isinstance(stale_assets, list):
                        raise VoiceStepError("chapter stale_asset_ids must be a list")
                    if old_asset not in stale_assets:
                        stale_assets.append(old_asset)
        voice["preview_asset_id"] = None
        voice["preview_accepted"] = False
        project_state["status"] = "awaiting_voice_preview"
    voice.update(voice_id=voice_id, gender=gender, style=style)
    return changed


def accept_voice_preview(project_state: dict[str, Any]) -> None:
    """Accept only a present generated preview and return to wizard state."""
    _, voice = _step4_state(project_state)
    asset_id = voice.get("preview_asset_id")
    if not isinstance(asset_id, str) or not asset_id.strip():
        raise VoiceStepError("a valid voice preview is required before acceptance")
    voice["preview_accepted"] = True
    project_state["status"] = "wizard"


def step5_continue_enabled(project_state: dict[str, Any]) -> bool:
    """Expose the enable condition without advancing to step 5."""
    if not isinstance(project_state, dict) or not isinstance(project_state.get("wizard"), dict):
        return False
    voice = project_state["wizard"].get("voice")
    if not isinstance(voice, dict):
        return False
    return all(
        isinstance(voice.get(key), str) and bool(voice[key].strip())
        for key in ("voice_id", "gender")
    ) and voice.get("preview_accepted") is True


def render_full_audio(
    project_state: dict[str, Any],
    *,
    render_full: Callable[..., Any],
    chapters: list[dict[str, Any]] | None = None,
) -> Any:
    """Gate full render, then mark the project as generating and call renderer."""
    require_tts_full_allowed(project_state, chapters=chapters)
    project_state["status"] = "generating"
    checkpoint = project_state.get("checkpoint")
    if isinstance(checkpoint, dict):
        resume_from = checkpoint.get("resume_from")
        if isinstance(resume_from, dict):
            resume_from["stage"] = "tts_full"
    return render_full(project_state=project_state)
