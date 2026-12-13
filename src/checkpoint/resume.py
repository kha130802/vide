"""Resume helpers preserving completed chapter records."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from .schema import CheckpointValidationError, validate_checkpoint


def prepare_resume(project_state: dict[str, Any]) -> dict[str, Any]:
    if project_state.get("status") != "paused_checkpoint":
        raise CheckpointValidationError("resume requires paused_checkpoint status")
    checkpoint = validate_checkpoint(project_state.get("checkpoint"))
    chapters = project_state.get("chapters")
    if not isinstance(chapters, list):
        raise CheckpointValidationError("chapters must be an array")
    # Copy the state, preserving every existing completed chapter verbatim. Incomplete
    # entries are retained too so downstream code can decide how to continue safely.
    resumed = deepcopy(project_state)
    resumed["status"] = "generating"
    resumed["resume_from"] = deepcopy(checkpoint["resume_from"])
    return resumed


def should_skip_chapter(chapter: dict[str, Any]) -> bool:
    return chapter.get("status") == "completed"
