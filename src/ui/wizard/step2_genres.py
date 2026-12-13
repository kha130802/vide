"""Multi-select and add-genre actions for wizard step 2."""
from __future__ import annotations

from typing import Any, Sequence

from ...wizard.steps import add_genre, select_genres


def select_multiple_genres(
    project_state: dict[str, Any], story_bible: dict[str, Any], genres: Sequence[str]
) -> list[str]:
    return select_genres(project_state, story_bible, genres)


def add_new_genre(project_state: dict[str, Any], story_bible: dict[str, Any], genre: str) -> bool:
    return add_genre(project_state, story_bible, genre)
