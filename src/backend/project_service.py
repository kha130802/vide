"""Read-only project workflow state and standard threshold loader."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from src.backend.paths import resolve_resource

STANDARD_THRESHOLDS: dict[str, Any] = {
    "schema_version": "1.0.0",
    "min_chapter_words": 1501,
    "preview_duration_seconds": 30,
    "max_expand_attempts": 3,
}

_TASK_ROW_RE = re.compile(
    r"^\|\s*(TASK-\d+)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|$"
)


def parse_state_tasks(state_text: str) -> list[dict[str, str]]:
    """Parse task rows from section 4 of planning/state.md."""
    tasks: list[dict[str, str]] = []
    for line in state_text.splitlines():
        match = _TASK_ROW_RE.match(line.strip())
        if not match:
            continue
        task_id, title, status, role, note = (part.strip() for part in match.groups())
        tasks.append(
            {
                "task_id": task_id,
                "title": title,
                "status": status,
                "role": role,
                "note": note,
            }
        )
    return tasks


def load_workflow_summary(state_path: Path | None = None) -> dict[str, Any]:
    """Load task statuses from planning/state.md alongside fixed spec thresholds."""
    resolved_state = state_path if state_path is not None else resolve_resource("planning/state.md")
    if not resolved_state.exists():
        return {
            "ok": False,
            "error": f"State file not found: {resolved_state}",
            "state_path": str(resolved_state),
            "tasks": [],
            "counts": {"total": 0, "done": 0, "in_progress": 0, "other": 0},
            "thresholds": dict(STANDARD_THRESHOLDS),
        }

    text = resolved_state.read_text(encoding="utf-8")
    tasks = parse_state_tasks(text)
    done_count = sum(1 for item in tasks if item["status"] == "done")
    in_progress_count = sum(1 for item in tasks if item["status"] == "in_progress")
    return {
        "ok": True,
        "error": None,
        "state_path": str(resolved_state),
        "tasks": tasks,
        "counts": {
            "total": len(tasks),
            "done": done_count,
            "in_progress": in_progress_count,
            "other": len(tasks) - done_count - in_progress_count,
        },
        "thresholds": dict(STANDARD_THRESHOLDS),
    }
