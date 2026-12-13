"""Generate a trimmed voice preview and gate full TTS rendering.

User-provided text is passed only as data to the provider callback. This module
never constructs prompts or system instructions.
"""
from __future__ import annotations

import io
import wave
from collections.abc import Callable, Mapping
from typing import Any

VOICE_PREVIEW_DURATION_SECONDS = 30
PREVIEW_MIN_DURATION_SECONDS = 27
PREVIEW_MAX_DURATION_SECONDS = 33
VALID_GENDERS = frozenset({"male", "female", "other"})


class TTSValidationError(ValueError):
    """Invalid TTS data, provider output, or state transition."""


class PreviewNotAccepted(RuntimeError):
    """Full TTS rendering is forbidden until a valid preview is accepted."""

    reason_code = "preview_not_accepted"

    def __init__(self) -> None:
        super().__init__(self.reason_code)


def _nonempty(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TTSValidationError(f"{field} must be non-empty text")
    return value.strip()


def preview_text(project_state: Mapping[str, Any]) -> str:
    """Choose first chapter body, otherwise user topic or outline, as plain data."""
    chapters = project_state.get("chapters", [])
    if isinstance(chapters, list):
        first = next(
            (item for item in chapters if isinstance(item, Mapping) and item.get("chapter_index") == 1),
            None,
        )
        if first is not None and isinstance(first.get("body"), str) and first["body"].strip():
            return first["body"].strip()
    wizard = project_state.get("wizard", {})
    if isinstance(wizard, Mapping):
        topic = wizard.get("topic")
        if isinstance(topic, str) and topic.strip():
            return topic.strip()
    outline = project_state.get("outline")
    if isinstance(outline, str) and outline.strip():
        return outline.strip()
    if isinstance(outline, list):
        parts = [str(item).strip() for item in outline if isinstance(item, str) and item.strip()]
        if parts:
            return "\n".join(parts)
    raise TTSValidationError("preview source text is missing")


def trim_wav_30_seconds(audio_data: bytes) -> tuple[bytes, float]:
    """Trim PCM WAV bytes at 30s and validate measurable duration in [27, 33]."""
    if not isinstance(audio_data, bytes) or not audio_data:
        raise TTSValidationError("preview audio must be non-empty WAV bytes")
    try:
        with wave.open(io.BytesIO(audio_data), "rb") as source:
            params = source.getparams()
            frame_rate = params.framerate
            if frame_rate <= 0:
                raise TTSValidationError("preview WAV has invalid frame rate")
            max_frames = VOICE_PREVIEW_DURATION_SECONDS * frame_rate
            frames = source.readframes(max_frames)
            with io.BytesIO() as output_buffer:
                with wave.open(output_buffer, "wb") as output:
                    output.setparams(params)
                    output.writeframes(frames)
                trimmed = output_buffer.getvalue()
        measured = len(frames) / (frame_rate * params.sampwidth * params.nchannels)
    except (wave.Error, EOFError) as exc:
        raise TTSValidationError("preview audio must be a readable WAV file") from exc
    if not PREVIEW_MIN_DURATION_SECONDS <= measured <= PREVIEW_MAX_DURATION_SECONDS:
        raise TTSValidationError("preview duration must be between 27 and 33 seconds")
    return trimmed, measured


def require_tts_full_allowed(
    project_state: Mapping[str, Any],
    *,
    chapters: list[dict[str, Any]] | None = None,
) -> None:
    """Enforce preview acceptance, then preserve TASK-04 chapter-length guard."""
    wizard = project_state.get("wizard")
    voice = wizard.get("voice") if isinstance(wizard, Mapping) else None
    if not isinstance(voice, Mapping) or voice.get("preview_accepted") is not True:
        raise PreviewNotAccepted()
    target_chapters = chapters if chapters is not None else project_state.get("chapters", [])
    if not isinstance(target_chapters, list):
        raise TTSValidationError("chapters must be a list")
    # Reuse the existing TASK-04 invariant without changing its files.
    from ..writer.guard import require_target_chapters_ready

    require_target_chapters_ready(target_chapters, "tts_full")


def _mark_stale_preview(project_state: dict[str, Any], asset_id: Any) -> None:
    """Record stale preview on schema-supported chapter metadata when possible.

    The project-state schema disallows arbitrary top-level keys; chapter records
    explicitly support `stale_asset_ids`. Without a chapter there is no asset
    ledger in this contract, so replacing the preview id invalidates the old one.
    """
    if not isinstance(asset_id, str) or not asset_id.strip():
        return
    chapters = project_state.get("chapters")
    if not isinstance(chapters, list):
        return
    first = next(
        (item for item in chapters if isinstance(item, dict) and item.get("chapter_index") == 1),
        None,
    )
    if first is None:
        return
    stale_assets = first.setdefault("stale_asset_ids", [])
    if not isinstance(stale_assets, list):
        raise TTSValidationError("chapter stale_asset_ids must be a list")
    if asset_id not in stale_assets:
        stale_assets.append(asset_id)


def generate_voice_preview(
    project_state: dict[str, Any],
    *,
    create_preview: Callable[..., bytes],
    save_preview: Callable[[bytes], str],
) -> dict[str, Any]:
    """Call the preview role, trim the returned WAV, save a new asset, update state.

    `create_preview` receives text and selected voice properties as data; callers
    are responsible for routing it to the provider's `tts_preview` role.
    """
    if not isinstance(project_state, dict) or not isinstance(project_state.get("wizard"), dict):
        raise TTSValidationError("project_state.wizard must be an object")
    wizard = project_state["wizard"]
    voice = wizard.get("voice")
    if not isinstance(voice, dict):
        raise TTSValidationError("wizard.voice must be an object")
    voice_id = _nonempty(voice.get("voice_id"), "voice_id")
    gender = voice.get("gender")
    if gender not in VALID_GENDERS:
        raise TTSValidationError("gender must be male, female, or other")
    style = _nonempty(voice.get("style"), "style")
    source_text = preview_text(project_state)

    prior_asset = voice.get("preview_asset_id")
    audio_data = create_preview(
        text=source_text,
        voice_id=voice_id,
        gender=gender,
        style=style,
        role="tts_preview",
    )
    trimmed_audio, measured = trim_wav_30_seconds(audio_data)
    asset_id = save_preview(trimmed_audio)
    if not isinstance(asset_id, str) or not asset_id.strip():
        raise TTSValidationError("preview save callback must return an asset id")

    _mark_stale_preview(project_state, prior_asset)
    voice["preview_asset_id"] = asset_id
    voice["preview_duration_seconds"] = VOICE_PREVIEW_DURATION_SECONDS
    voice["preview_accepted"] = False
    # Actual file measurement is returned separately; contract field remains const 30.
    project_state["status"] = "awaiting_voice_preview"
    return {
        "preview_asset_id": asset_id,
        "preview_duration_seconds": VOICE_PREVIEW_DURATION_SECONDS,
        "measured_duration_seconds": measured,
        "preview_accepted": False,
    }
