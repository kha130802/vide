"""Publish job orchestration and atomic JSON persistence."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from src.publish.guardrails import evaluate_guardrails


def process_publish_job(
    job: Mapping[str, Any],
    channels: list[Mapping[str, Any]],
    platform_rules: list[Mapping[str, Any]],
    asset: Mapping[str, Any] | None,
    *,
    now: datetime | None = None,
    chapters: list[Mapping[str, Any]] | None = None,
    approved: bool = False,
    execute_scheduled: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Evaluate job and return (job, updated channels) without mutating inputs."""
    evaluated = evaluate_guardrails(
        job, channels, platform_rules, asset,
        now=now, chapters=chapters, approved=approved,
        execute_scheduled=execute_scheduled,
    )
    updated_channels = [dict(channel) for channel in channels]
    update = evaluated.pop("_channel_update", None)
    if update:
        for channel in updated_channels:
            if channel.get("channel_id") == update["channel_id"]:
                channel["posts_count_today"] = update["posts_count_today"]
                channel["last_published_at"] = update["last_published_at"]
                break
    return evaluated, updated_channels


def process_project_state(
    state: Mapping[str, Any],
    assets: Mapping[str, Mapping[str, Any]],
    *,
    now: datetime | None = None,
    approved_job_ids: set[str] | None = None,
    execute_scheduled: bool = False,
) -> dict[str, Any]:
    """Return updated project state after processing eligible jobs.

    Assets are indexed by asset_id. This only mutates the returned copy.
    """
    result = dict(state)
    channels = [dict(item) for item in state.get("channels", [])]
    jobs = []
    approved_ids = approved_job_ids or set()
    for job in state.get("publish_jobs", []):
        asset = assets.get(job.get("asset_id")) if job.get("asset_id") else None
        updated_job, channels = process_publish_job(
            job, channels, state.get("platform_rules", []), asset,
            now=now, chapters=state.get("chapters", []),
            approved=job.get("job_id") in approved_ids,
            execute_scheduled=execute_scheduled,
        )
        jobs.append(updated_job)
    result["channels"] = channels
    result["publish_jobs"] = jobs
    return result


def atomic_write_json(path: str | os.PathLike[str], value: Any) -> None:
    """Atomically replace JSON file using a flushed/fsynced sibling temp file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent,
            prefix=f".{target.name}.", suffix=".tmp", delete=False,
        ) as handle:
            temp_path = handle.name
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except FileNotFoundError:
                pass
