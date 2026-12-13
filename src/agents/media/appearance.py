"""Media-format routing, appearance locks, and capability-safe arguments.

Scene descriptions and character prompts are treated as user data. This module
never constructs a system prompt or invokes a model itself.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any


MEDIA_FORMATS = frozenset({"video_ai", "audio_static_image"})


class MediaValidationError(ValueError):
    """A media input is invalid or violates the selected format contract."""


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MediaValidationError(f"{field} must be non-empty text")
    return value


def supported_generation_parameters(
    character: Mapping[str, Any], model: Mapping[str, Any]
) -> dict[str, Any]:
    """Build only parameters explicitly supported by the selected model."""
    if not isinstance(character, Mapping) or not isinstance(model, Mapping):
        raise MediaValidationError("character and model must be objects")
    params: dict[str, Any] = {}
    if model.get("supports_seed") is True:
        seed = character.get("seed")
        if seed is not None:
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise MediaValidationError("seed must be an integer when supplied")
            params["seed"] = seed
    if model.get("supports_reference_image") is True:
        asset_id = character.get("reference_asset_id")
        if asset_id is not None:
            if not isinstance(asset_id, str) or not asset_id.strip():
                raise MediaValidationError("reference_asset_id must be non-empty when supplied")
            params["reference_asset_id"] = asset_id
    return params


def prepare_scene_prompt(
    scene: Mapping[str, Any], characters: Sequence[Mapping[str, Any]]
) -> str:
    """Prepend unchanged appearance locks for characters explicitly in scene."""
    if not isinstance(scene, Mapping):
        raise MediaValidationError("scene must be an object")
    description = _required_text(scene.get("description"), "scene description")
    scene_ids = scene.get("character_ids")
    if isinstance(scene_ids, (str, bytes)) or not isinstance(scene_ids, Sequence):
        raise MediaValidationError("scene character_ids must be a sequence")
    if not isinstance(characters, Sequence):
        raise MediaValidationError("characters must be a sequence")
    by_id: dict[str, Mapping[str, Any]] = {}
    for character in characters:
        if not isinstance(character, Mapping):
            raise MediaValidationError("each character must be an object")
        character_id = character.get("character_id")
        if isinstance(character_id, str):
            by_id[character_id] = character

    locks: list[str] = []
    seen: set[str] = set()
    for character_id in scene_ids:
        if not isinstance(character_id, str) or not character_id:
            raise MediaValidationError("scene character ids must be non-empty strings")
        if character_id in seen:
            continue
        seen.add(character_id)
        character = by_id.get(character_id)
        if character is None:
            raise MediaValidationError("scene references an unknown character")
        lock = _required_text(character.get("appearance_lock_prompt"), "appearance_lock_prompt")
        locks.append(lock)
    if not locks:
        return description
    return "\n".join([*locks, description])


def generate_project_media(
    project_state: dict[str, Any],
    scenes: Sequence[Mapping[str, Any]],
    characters: Sequence[Mapping[str, Any]],
    model: Mapping[str, Any],
    *,
    create_scene_video: Callable[..., Any],
    create_static_image: Callable[..., Any],
) -> list[Any]:
    """Create video per scene or exactly one static image, according to format.

    The callbacks receive prepared prompt and only capability-supported model
    parameters. Audio mode never calls the video callback.
    """
    if not isinstance(project_state, dict):
        raise MediaValidationError("project_state must be an object")
    wizard = project_state.get("wizard")
    if not isinstance(wizard, dict):
        raise MediaValidationError("project_state.wizard must be an object")
    media_format = wizard.get("media_format")
    if media_format not in MEDIA_FORMATS:
        raise MediaValidationError("wizard.media_format is invalid")
    if not isinstance(scenes, Sequence) or isinstance(scenes, (str, bytes)):
        raise MediaValidationError("scenes must be a sequence")
    if not isinstance(characters, Sequence) or isinstance(characters, (str, bytes)):
        raise MediaValidationError("characters must be a sequence")
    if not isinstance(model, Mapping):
        raise MediaValidationError("model must be an object")

    if media_format == "audio_static_image":
        if scenes:
            # No scene video generation in audio/static-image mode. Use one
            # representative static-image prompt rather than scene iteration.
            prompt = _required_text(scenes[0].get("description"), "static image description")
        else:
            prompt = _required_text(wizard.get("topic"), "topic")
        asset_id = create_static_image(prompt=prompt)
        if not isinstance(asset_id, str) or not asset_id.strip():
            raise MediaValidationError("static image callback must return an asset id")
        project_state["static_image_asset_id"] = asset_id
        return [asset_id]

    results: list[Any] = []
    for scene in scenes:
        prompt = prepare_scene_prompt(scene, characters)
        params: dict[str, Any] = {"prompt": prompt}
        for character_id in scene.get("character_ids", []):
            character = next(
                (item for item in characters if item.get("character_id") == character_id), None
            )
            if character is None:
                continue  # prepare_scene_prompt raises; retained as defensive guard.
            params.update(supported_generation_parameters(character, model))
        results.append(create_scene_video(**params))
    return results
