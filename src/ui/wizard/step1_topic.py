"""Topic input actions for wizard step 1."""
from __future__ import annotations

from typing import Any, Mapping

from ...wizard.steps import can_continue_from_step1, set_topic


def submit_topic(project_state: dict[str, Any], story_bible: dict[str, Any], topic: str) -> str:
    return set_topic(project_state, story_bible, topic)


def topic_can_continue(project_state: Mapping[str, Any]) -> bool:
    return can_continue_from_step1(project_state)
