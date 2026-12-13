"""Action behind the wizard genre '+' control."""
from __future__ import annotations

from typing import Any

from .step2_genres import add_new_genre


def on_add_genre(project_state: dict[str, Any], story_bible: dict[str, Any], genre_input: str) -> bool:
    return add_new_genre(project_state, story_bible, genre_input)
