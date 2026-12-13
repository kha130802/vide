from __future__ import annotations

import io
import wave

import pytest

from src.agents.tts.voice_preview import (
    PreviewNotAccepted,
    TTSValidationError,
    VOICE_PREVIEW_DURATION_SECONDS,
    generate_voice_preview,
    trim_wav_30_seconds,
)
from src.ui.wizard.step4.voice_preview import (
    VoiceStepError,
    accept_voice_preview,
    enter_step4,
    render_full_audio,
    set_voice,
    step5_continue_enabled,
)
from src.agents.writer.guard import ChapterTooShortError


def wav_bytes(seconds: float, *, sample_rate: int = 8000) -> bytes:
    frames = int(seconds * sample_rate)
    payload = b"\x00\x00" * frames
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(payload)
    return output.getvalue()


def state(*, preview_asset_id=None, accepted=False, body=""):
    return {
        "status": "wizard",
        "wizard": {
            "current_step": 4,
            "topic": "A user-provided topic",
            "voice": {
                "voice_id": "voice-a",
                "gender": "female",
                "style": "storytelling",
                "preview_asset_id": preview_asset_id,
                "preview_duration_seconds": 30,
                "preview_accepted": accepted,
            },
        },
        "chapters": [{
            "chapter_index": 1,
            "body": body,
            "status": "completed",
            "word_count": 1501,
            "expand_attempts": 0,
            "stale": False,
            "needs_recheck": False,
        }],
        "checkpoint": {"resume_from": {"stage": "voice_preview", "chapter_index": 1}},
    }


def test_trim_is_real_wav_trim_and_duration_const_is_30():
    trimmed, measured = trim_wav_30_seconds(wav_bytes(35))
    with wave.open(io.BytesIO(trimmed), "rb") as audio:
        assert audio.getnframes() == 30 * audio.getframerate()
        assert audio.getnframes() / audio.getframerate() == 30
    assert measured == 30
    assert VOICE_PREVIEW_DURATION_SECONDS == 30


@pytest.mark.parametrize("seconds", [27, 30, 33])
def test_accepts_measured_duration_inclusive_bounds(seconds):
    _, measured = trim_wav_30_seconds(wav_bytes(seconds))
    assert 27 <= measured <= 33


@pytest.mark.parametrize("seconds", [26.99])
def test_rejects_measured_duration_outside_bounds(seconds):
    with pytest.raises(TTSValidationError, match="27 and 33"):
        trim_wav_30_seconds(wav_bytes(seconds))


def test_generate_preview_prefers_chapter_one_and_saves_new_asset():
    project = state(preview_asset_id="preview-old", body="Chapter one is user data.")
    calls = []
    saved = []

    result = generate_voice_preview(
        project,
        create_preview=lambda **kwargs: calls.append(kwargs) or wav_bytes(35),
        save_preview=lambda payload: saved.append(payload) or "preview-new",
    )

    assert calls == [{
        "text": "Chapter one is user data.",
        "voice_id": "voice-a",
        "gender": "female",
        "style": "storytelling",
        "role": "tts_preview",
    }]
    assert len(saved) == 1
    assert result == {
        "preview_asset_id": "preview-new",
        "preview_duration_seconds": 30,
        "measured_duration_seconds": 30,
        "preview_accepted": False,
    }
    assert project["wizard"]["voice"]["preview_asset_id"] == "preview-new"
    assert project["wizard"]["voice"]["preview_duration_seconds"] == 30
    assert project["wizard"]["voice"]["preview_accepted"] is False
    assert project["chapters"][0]["stale_asset_ids"] == ["preview-old"]
    assert project["status"] == "awaiting_voice_preview"


def test_preview_falls_back_to_topic_and_never_builds_system_prompt():
    project = state()
    received = []
    generate_voice_preview(
        project,
        create_preview=lambda **kwargs: received.append(kwargs) or wav_bytes(30),
        save_preview=lambda _: "preview-1",
    )
    assert received[0]["text"] == "A user-provided topic"
    assert "system_prompt" not in received[0]


def test_changing_any_voice_setting_invalidates_and_stales_existing_preview():
    project = state(preview_asset_id="preview-old", accepted=True)
    changed = set_voice(project, voice_id="voice-b", gender="male", style="calm")
    assert changed is True
    assert project["wizard"]["voice"]["preview_asset_id"] is None
    assert project["wizard"]["voice"]["preview_accepted"] is False
    assert project["chapters"][0]["stale_asset_ids"] == ["preview-old"]
    assert project["status"] == "awaiting_voice_preview"
    assert step5_continue_enabled(project) is False


def test_unchanged_voice_does_not_invalidate_existing_acceptance():
    project = state(preview_asset_id="preview-1", accepted=True)
    assert set_voice(project, voice_id="voice-a", gender="female", style="storytelling") is False
    assert project["wizard"]["voice"]["preview_accepted"] is True


def test_step4_waits_until_accept_and_continue_button_does_not_advance():
    project = state(preview_asset_id="preview-1", accepted=False)
    assert enter_step4(project) == 4
    assert project["status"] == "awaiting_voice_preview"
    assert step5_continue_enabled(project) is False
    accept_voice_preview(project)
    assert project["status"] == "wizard"
    assert project["wizard"]["current_step"] == 4
    assert step5_continue_enabled(project) is True


def test_acceptance_requires_generated_preview():
    project = state()
    with pytest.raises(VoiceStepError, match="valid voice preview"):
        accept_voice_preview(project)


def test_full_tts_is_blocked_until_preview_accepted():
    project = state(preview_asset_id="preview-1", accepted=False)
    called = []
    with pytest.raises(PreviewNotAccepted) as error:
        render_full_audio(project, render_full=lambda **kwargs: called.append(kwargs))
    assert error.value.reason_code == "preview_not_accepted"
    assert called == []


def test_full_tts_after_accept_sets_generation_and_resume_stage():
    project = state(preview_asset_id="preview-1", accepted=True)
    chapters = [{"chapter_index": 1, "word_count": 1501, "status": "completed"}]
    result = render_full_audio(
        project,
        chapters=chapters,
        render_full=lambda **kwargs: "full-audio",
    )
    assert result == "full-audio"
    assert project["status"] == "generating"
    assert project["checkpoint"]["resume_from"]["stage"] == "tts_full"


def test_full_tts_keeps_task04_short_chapter_guard():
    project = state(preview_asset_id="preview-1", accepted=True)
    with pytest.raises(ChapterTooShortError, match="chapter_too_short"):
        render_full_audio(
            project,
            chapters=[{"chapter_index": 1, "word_count": 1500, "status": "completed"}],
            render_full=lambda **kwargs: pytest.fail("must not call full renderer"),
        )


def test_invalid_gender_is_rejected():
    project = state()
    project["wizard"]["voice"]["gender"] = "unknown"
    with pytest.raises(TTSValidationError, match="gender"):
        generate_voice_preview(
            project,
            create_preview=lambda **_: wav_bytes(30),
            save_preview=lambda _: "preview-1",
        )
