from __future__ import annotations

import pytest

from src.agents.media.appearance import (
    MediaValidationError,
    generate_project_media,
    prepare_scene_prompt,
    supported_generation_parameters,
)
from src.ui.wizard.step3.media_format import (
    MediaFormatError,
    choose_media_format,
    enter_step4,
)


def character(character_id="hero", lock="same face and red coat", **extra):
    return {
        "character_id": character_id,
        "name": character_id,
        "appearance_lock_prompt": lock,
        **extra,
    }


def test_audio_static_image_creates_exactly_one_image_and_no_scene_video():
    state = {
        "status": "generating",
        "wizard": {"media_format": "audio_static_image", "topic": "A calm story"},
    }
    image_calls = []
    video_calls = []

    assets = generate_project_media(
        state,
        [
            {"description": "Scene one", "character_ids": ["hero"]},
            {"description": "Scene two", "character_ids": ["hero"]},
        ],
        [character()],
        {"supports_seed": True, "supports_reference_image": True},
        create_scene_video=lambda **kwargs: video_calls.append(kwargs),
        create_static_image=lambda **kwargs: image_calls.append(kwargs) or "image-1",
    )

    assert assets == ["image-1"]
    assert state["static_image_asset_id"] == "image-1"
    assert len(image_calls) == 1
    assert image_calls[0] == {"prompt": "Scene one"}
    assert video_calls == []


def test_audio_static_image_uses_topic_if_there_are_no_scenes():
    state = {"wizard": {"media_format": "audio_static_image", "topic": "A topic"}}
    calls = []
    generate_project_media(
        state, [], [], {}, create_scene_video=lambda **_: pytest.fail("must not render video"),
        create_static_image=lambda **kwargs: calls.append(kwargs) or "cover-1",
    )
    assert calls == [{"prompt": "A topic"}]
    assert state["static_image_asset_id"] == "cover-1"


def test_video_scene_prompt_contains_exact_locks_for_present_characters():
    scene = {"description": "At the station", "character_ids": ["hero", "guide"]}
    characters = [
        character("hero", "unchanged hero: blue coat"),
        character("guide", "unchanged guide: silver hair"),
        character("extra", "must not appear"),
    ]

    prompt = prepare_scene_prompt(scene, characters)

    assert prompt == "unchanged hero: blue coat\nunchanged guide: silver hair\nAt the station"
    assert "must not appear" not in prompt


def test_video_generation_uses_locks_and_only_supported_nonempty_parameters():
    state = {"wizard": {"media_format": "video_ai"}}
    character_data = character(
        seed=0,
        reference_asset_id="ref-1",
    )
    calls = []
    results = generate_project_media(
        state,
        [{"description": "Walking", "character_ids": ["hero"]}],
        [character_data],
        {"supports_seed": True, "supports_reference_image": True},
        create_scene_video=lambda **kwargs: calls.append(kwargs) or "video-1",
        create_static_image=lambda **_: pytest.fail("must not create static image"),
    )

    assert results == ["video-1"]
    assert calls == [{
        "prompt": "same face and red coat\nWalking",
        "seed": 0,
        "reference_asset_id": "ref-1",
    }]


@pytest.mark.parametrize(
    "capabilities",
    [
        {"supports_seed": False, "supports_reference_image": False},
        {"supports_seed": False, "supports_reference_image": True},
        {"supports_seed": True, "supports_reference_image": False},
    ],
)
def test_unsupported_capability_parameters_are_omitted(capabilities):
    character_data = character(seed=42, reference_asset_id="ref-1")
    params = supported_generation_parameters(character_data, capabilities)
    assert ("seed" in params) is (capabilities["supports_seed"] is True)
    assert ("reference_asset_id" in params) is (capabilities["supports_reference_image"] is True)
    assert all(value is not None and value != "" for value in params.values())


def test_none_optional_values_are_not_sent_even_when_capability_is_supported():
    assert supported_generation_parameters(
        character(seed=None, reference_asset_id=None),
        {"supports_seed": True, "supports_reference_image": True},
    ) == {}


def test_invalid_empty_reference_is_rejected_if_supported():
    with pytest.raises(MediaValidationError, match="reference_asset_id"):
        supported_generation_parameters(
            character(reference_asset_id=" "), {"supports_reference_image": True}
        )


def test_wizard_must_select_valid_format_before_entering_step4():
    state = {"status": "wizard", "wizard": {"current_step": 3, "media_format": None}}
    with pytest.raises(MediaFormatError, match="before entering"):
        enter_step4(state)

    assert choose_media_format(state, "video_ai") == "video_ai"
    assert state["wizard"]["media_format"] == "video_ai"
    assert state["wizard"]["current_step"] == 3
    assert enter_step4(state) == 4
    assert state["wizard"]["current_step"] == 4
    assert state["status"] == "awaiting_voice_preview"


def test_wizard_rejects_invalid_format_and_wrong_step():
    state = {"wizard": {"current_step": 3, "media_format": None}}
    with pytest.raises(MediaFormatError):
        choose_media_format(state, "")
    state["wizard"]["current_step"] = 2
    with pytest.raises(MediaFormatError, match="step 3"):
        choose_media_format(state, "audio_static_image")
