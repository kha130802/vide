"""Convert normalized provider failures into persisted project checkpoints."""
from __future__ import annotations

from typing import Any

from .schema import CAPABILITY_GROUPS, CheckpointValidationError, safe_reason_message, validate_checkpoint
from .store import atomic_write_project_state
from ..runtime.provider_client.errors import ProviderError, normalize_provider_error


def create_checkpoint(
    project_state: dict[str, Any],
    *,
    error: BaseException | ProviderError,
    chapter_index: int,
    chapter_count: int,
    failed_capability_group: str | None,
) -> dict[str, Any]:
    if project_state.get("status") != "generating":
        raise CheckpointValidationError("checkpoint input must be in generating state")
    if isinstance(chapter_index, bool) or not isinstance(chapter_index, int) or chapter_index < 1:
        raise CheckpointValidationError("chapter_index must be >= 1")
    if isinstance(chapter_count, bool) or not isinstance(chapter_count, int) or chapter_count < chapter_index:
        raise CheckpointValidationError("chapter_count must be >= chapter_index")
    if failed_capability_group not in CAPABILITY_GROUPS:
        raise CheckpointValidationError("failed_capability_group must be a supported capability group")
    normalized = normalize_provider_error(error)
    if normalized is None:
        raise CheckpointValidationError("unsupported provider failure")
    reason = normalized.reason_code
    if reason not in {"http_429", "credit_exhausted", "network_error"}:
        raise CheckpointValidationError("unsupported checkpoint failure")
    checkpoint = validate_checkpoint({
        "last_completed_chapter": chapter_index - 1,
        "total_chapters": chapter_count,
        "reason_code": reason,
        "reason_message": safe_reason_message(reason, chapter_index, chapter_count),
        "resume_from": {"stage": "write_chapter", "chapter_index": chapter_index},
        "open_config_ui": True,
        "failed_capability_group": failed_capability_group,
    })
    project_state["checkpoint"] = checkpoint
    project_state["status"] = "paused_checkpoint"
    return project_state


def checkpoint_provider_failure(
    project_state: dict[str, Any],
    *,
    error: BaseException | ProviderError,
    chapter_index: int,
    chapter_count: int,
    failed_capability_group: str | None,
    state_path: str,
) -> dict[str, Any]:
    updated = create_checkpoint(
        project_state,
        error=error,
        chapter_index=chapter_index,
        chapter_count=chapter_count,
        failed_capability_group=failed_capability_group,
    )
    atomic_write_project_state(state_path, updated)
    return updated
