from __future__ import annotations

import json

import pytest

from src.ui.wizard.genre_plus import on_add_genre
from src.ui.wizard.step1_topic import submit_topic, topic_can_continue
from src.ui.wizard.step2_genres import select_multiple_genres
from src.wizard.steps import (
    MIN_CHAPTER_WORDS,
    WizardValidationError,
    atomic_write_json,
    begin_generate,
    create_wizard_state,
    set_chapter_count,
)


def state():
    wizard = create_wizard_state(current_step=1)
    project = {"status": "wizard", "wizard": wizard, "checkpoint": {"total_chapters": 1}, "chapters": []}
    bible = {"topic": "", "genres": []}
    return project, bible


def test_topic_trim_and_sync_with_bible():
    project, bible = state()
    assert submit_topic(project, bible, "  Space opera  ") == "Space opera"
    assert project["wizard"]["topic"] == bible["topic"] == "Space opera"
    assert project["status"] == "wizard"
    assert topic_can_continue(project)


@pytest.mark.parametrize("topic", ["", "   ", "\t\n"])
def test_topic_blank_is_rejected_and_cannot_continue(topic):
    project, bible = state()
    assert not topic_can_continue(project)
    with pytest.raises(WizardValidationError):
        submit_topic(project, bible, topic)


def test_multi_select_genres_unique_trimmed_and_synced():
    project, bible = state()
    selected = select_multiple_genres(project, bible, ["  Mystery ", "Fantasy", "mystery"])
    assert selected == ["Mystery", "Fantasy"]
    assert project["wizard"]["genres"] == bible["genres"] == selected
    assert project["wizard"]["current_step"] == 2
    assert project["status"] == "wizard"


def test_plus_trims_appends_unique_and_rejects_whitespace():
    project, bible = state()
    select_multiple_genres(project, bible, ["Fantasy"])
    assert on_add_genre(project, bible, "  Drama ") is True
    assert on_add_genre(project, bible, " drama ") is False
    assert project["wizard"]["genres"] == ["Fantasy", "Drama"]
    assert bible["genres"] == project["wizard"]["genres"]
    with pytest.raises(WizardValidationError):
        on_add_genre(project, bible, "   ")


@pytest.mark.parametrize("value", [0, -1, 1.0, True, "2"])
def test_chapter_count_rejects_invalid_values(value):
    project, _ = state()
    with pytest.raises(WizardValidationError):
        set_chapter_count(project, value)


def test_chapter_count_and_generation_checkpoint_total_sync():
    project, _ = state()
    set_chapter_count(project, 7)
    assert project["status"] == "wizard"
    begin_generate(project)
    assert project["status"] == "generating"
    assert project["checkpoint"]["total_chapters"] == project["wizard"]["chapter_count"] == 7


def test_step_schema_constants_and_atomic_json_write(monkeypatch):
    import io
    from pathlib import Path

    project, _ = state()
    wizard = project["wizard"]
    assert wizard["min_chapter_words"] == MIN_CHAPTER_WORDS == 1501
    assert wizard["current_step"] == 1
    assert wizard["media_format"] is None
    assert wizard["voice"]["preview_duration_seconds"] == 30
    assert wizard["voice"]["preview_accepted"] is False

    buffers = []

    class MemoryTemp(io.StringIO):
        name = "memory-temp"

        def fileno(self):
            return 1

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.contents = self.getvalue()
            self.close()

    def make_temp(**_kwargs):
        stream = MemoryTemp()
        buffers.append(stream)
        return stream

    monkeypatch.setattr("src.wizard.steps.tempfile.NamedTemporaryFile", make_temp)
    monkeypatch.setattr("src.wizard.steps.os.fsync", lambda _fd: None)
    monkeypatch.setattr(Path, "mkdir", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("src.wizard.steps.os.replace", lambda *_args: (_ for _ in ()).throw(OSError("replace failure")))
    with pytest.raises(OSError, match="replace failure"):
        atomic_write_json(Path("existing-project-state.json"), project)
    # JSON was completely serialized and flushed to the sibling temp before replace;
    # replace failure leaves the target untouched (the operation never opens it).
    assert json.loads(buffers[0].contents) == project
