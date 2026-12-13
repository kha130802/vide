from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from src.publish.channels.manager import (
    ChannelValidationError,
    add_channel,
    atomic_write_project_state,
    validate_channel,
)
from src.ui.channels.step5 import (
    Step5TransitionError,
    add_channel_from_form,
    continue_to_step5,
    step5_prerequisites_met,
)


def channel(channel_id="channel-1", **overrides):
    result = {
        "channel_id": channel_id,
        "display_name": "  Sample Channel  ",
        "platform": "youtube",
        "credentials_ref": "env:TEST_API_KEY",
        "aspect_ratio_target": "16:9",
        "enabled": True,
        "max_posts_per_day": 3,
        "posts_count_today": 0,
        "min_interval_minutes": 30,
    }
    result.update(overrides)
    return result


def complete_project_state():
    return {
        "status": "wizard",
        "wizard": {
            "current_step": 4,
            "topic": "A topic",
            "genres": ["adventure"],
            "chapter_count": 2,
            "min_chapter_words": 1501,
            "media_format": "video_ai",
            "voice": {
                "voice_id": "voice-1",
                "gender": "female",
                "style": "storytelling",
                "preview_accepted": True,
                "preview_duration_seconds": 30,
            },
        },
        "channels": [],
    }


def test_plus_appends_channels_and_preserves_existing_entries():
    project = {"channels": [channel("channel-old")]}
    created = add_channel_from_form(project, channel("channel-new", display_name=" New "))
    assert created["channel_id"] == "channel-new"
    assert created["display_name"] == "New"
    assert [item["channel_id"] for item in project["channels"]] == ["channel-old", "channel-new"]


def test_duplicate_channel_id_is_rejected_without_replacing_existing_entry():
    old = channel("channel-1", display_name="Original")
    project = {"channels": [old]}
    with pytest.raises(ChannelValidationError, match="unique"):
        add_channel(project, channel("channel-1", display_name="Replacement"))
    assert project["channels"] == [old]


@pytest.mark.parametrize("platform", ["youtube", "tiktok", "facebook", "other"])
def test_contract_platform_values_are_accepted(platform):
    assert validate_channel(channel(platform=platform))["platform"] == platform


@pytest.mark.parametrize("platform", ["YouTube", "TikTok", "Instagram", ""])
def test_invalid_platform_and_casing_are_rejected(platform):
    with pytest.raises(ChannelValidationError, match="platform"):
        validate_channel(channel(platform=platform))


@pytest.mark.parametrize("credentials_ref", ["env:TEST_API_KEY", "secretstore:youtube_channel_1"])
def test_secret_reference_patterns_are_accepted(credentials_ref):
    assert validate_channel(channel(credentials_ref=credentials_ref))["credentials_ref"] == credentials_ref


@pytest.mark.parametrize("credentials_ref", ["raw-secret-value", "Bearer abcdefghijkl", "env:lowercase", "secretstore:"])
def test_invalid_secret_reference_is_rejected(credentials_ref):
    with pytest.raises(ChannelValidationError, match="credentials_ref"):
        validate_channel(channel(credentials_ref=credentials_ref))


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_posts_per_day", 0),
        ("max_posts_per_day", True),
        ("posts_count_today", -1),
        ("posts_count_today", True),
        ("min_interval_minutes", -1),
        ("min_interval_minutes", False),
    ],
)
def test_frequency_integer_constraints(field, value):
    with pytest.raises(ChannelValidationError, match=field):
        validate_channel(channel(**{field: value}))


def test_posts_count_cannot_exceed_daily_limit_on_add():
    with pytest.raises(ChannelValidationError, match="cannot exceed"):
        validate_channel(channel(posts_count_today=4))


def test_display_name_is_trimmed_and_required_fields_are_validated():
    result = validate_channel(channel(display_name="  Display  ", aspect_ratio_target="  9:16  "))
    assert result["display_name"] == "Display"
    assert result["aspect_ratio_target"] == "9:16"
    with pytest.raises(ChannelValidationError, match="display_name"):
        validate_channel(channel(display_name="   "))


def test_optional_last_published_at_requires_iso_datetime_with_timezone():
    assert validate_channel(channel(last_published_at="2026-12-13T12:30:00+07:00"))["last_published_at"]
    with pytest.raises(ChannelValidationError, match="last_published_at"):
        validate_channel(channel(last_published_at="2026-12-13 12:30:00"))


def test_additional_properties_are_rejected():
    with pytest.raises(ChannelValidationError, match="unsupported"):
        validate_channel(channel(extra="not-in-contract"))


def test_atomic_state_persistence_writes_valid_json():
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
        target = Path(directory) / "project_state.json"
        state = {"schema_version": "1.0.0", "channels": [channel()]}
        atomic_write_project_state(target, state)
        assert json.loads(target.read_text(encoding="utf-8")) == state
        assert list(Path(directory).glob("*.tmp")) == []


def test_atomic_replace_failure_keeps_original_target(monkeypatch):
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
        target = Path(directory) / "project_state.json"
        target.write_text('{"original": true}\n', encoding="utf-8")

        def fail_replace(_source, _target):
            raise OSError("replace failed")

        monkeypatch.setattr("src.publish.channels.manager.os.replace", fail_replace)
        with pytest.raises(OSError, match="replace failed"):
            atomic_write_project_state(target, {"new": True})
        assert target.read_text(encoding="utf-8") == '{"original": true}\n'
        assert list(Path(directory).glob("*.tmp")) == []


def test_step5_gate_requires_all_spec_prerequisites_and_does_not_advance_early():
    project = complete_project_state()
    assert step5_prerequisites_met(project) is True
    assert continue_to_step5(project) == 5
    assert project["wizard"]["current_step"] == 5

    for field, value in (
        ("topic", " "),
        ("genres", []),
        ("chapter_count", 0),
        ("min_chapter_words", 1500),
        ("media_format", None),
        ("voice", {"voice_id": "voice-1", "gender": "female", "preview_accepted": False}),
    ):
        blocked = complete_project_state()
        blocked["wizard"][field] = value
        assert step5_prerequisites_met(blocked) is False
        with pytest.raises(Step5TransitionError, match="prerequisites"):
            continue_to_step5(blocked)
        assert blocked["wizard"]["current_step"] == 4


def test_step5_gate_rejects_wrong_current_step_and_invalid_gender():
    project = complete_project_state()
    project["wizard"]["current_step"] = 3
    with pytest.raises(Step5TransitionError, match="step 4"):
        continue_to_step5(project)
    project = complete_project_state()
    project["wizard"]["voice"]["gender"] = ""
    assert not step5_prerequisites_met(project)
