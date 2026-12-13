"""Validate channels and atomically persist project state.

Channel names and other form values remain data; this module does not construct
prompts or invoke model/system instructions.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

PLATFORMS = frozenset({"youtube", "tiktok", "facebook", "other"})
_CREDENTIALS_REF_RE = re.compile(r"^(env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)$")
_ALLOWED_FIELDS = frozenset({
    "channel_id",
    "display_name",
    "platform",
    "credentials_ref",
    "aspect_ratio_target",
    "enabled",
    "max_posts_per_day",
    "posts_count_today",
    "min_interval_minutes",
    "last_published_at",
})
_REQUIRED_FIELDS = _ALLOWED_FIELDS - {"last_published_at"}


class ChannelValidationError(ValueError):
    """A channel payload or project-state operation violates the contract."""


def _required_text(value: Any, field: str, *, trim: bool = False) -> str:
    if not isinstance(value, str):
        raise ChannelValidationError(f"{field} must be non-empty text")
    normalized = value.strip() if trim else value
    if not normalized.strip():
        raise ChannelValidationError(f"{field} must be non-empty text")
    return normalized


def _integer(value: Any, field: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ChannelValidationError(f"{field} must be an integer >= {minimum}")
    return value


def _validate_date_time(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ChannelValidationError("last_published_at must be ISO-8601 text or null")
    try:
        normalized = value.strip()
        # The contract uses JSON Schema date-time, which requires a timezone.
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ChannelValidationError("last_published_at must be ISO-8601 text or null") from exc
    if parsed.tzinfo is None:
        raise ChannelValidationError("last_published_at must include a timezone")
    return normalized


def validate_channel(channel: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize one object against contract `$defs.channel`."""
    if not isinstance(channel, Mapping):
        raise ChannelValidationError("channel must be an object")
    keys = set(channel)
    extra = keys - _ALLOWED_FIELDS
    missing = _REQUIRED_FIELDS - keys
    if extra:
        raise ChannelValidationError("channel contains unsupported fields")
    if missing:
        raise ChannelValidationError("channel is missing required fields")

    normalized: dict[str, Any] = {
        "channel_id": _required_text(channel["channel_id"], "channel_id"),
        "display_name": _required_text(channel["display_name"], "display_name", trim=True),
        "platform": channel["platform"],
        "credentials_ref": channel["credentials_ref"],
        "aspect_ratio_target": _required_text(channel["aspect_ratio_target"], "aspect_ratio_target", trim=True),
        "enabled": channel["enabled"],
        "max_posts_per_day": _integer(channel["max_posts_per_day"], "max_posts_per_day", 1),
        "posts_count_today": _integer(channel["posts_count_today"], "posts_count_today", 0),
        "min_interval_minutes": _integer(channel["min_interval_minutes"], "min_interval_minutes", 0),
    }
    if not isinstance(normalized["platform"], str) or normalized["platform"] not in PLATFORMS:
        raise ChannelValidationError("platform is not supported")
    credentials_ref = normalized["credentials_ref"]
    if not isinstance(credentials_ref, str) or not _CREDENTIALS_REF_RE.fullmatch(credentials_ref):
        raise ChannelValidationError("credentials_ref must be a valid secret reference")
    if not isinstance(normalized["enabled"], bool):
        raise ChannelValidationError("enabled must be a boolean")
    if normalized["posts_count_today"] > normalized["max_posts_per_day"]:
        raise ChannelValidationError("posts_count_today cannot exceed max_posts_per_day when adding a channel")
    if "last_published_at" in channel:
        normalized["last_published_at"] = _validate_date_time(channel["last_published_at"])
    return normalized


def add_channel(project_state: dict[str, Any], channel: Mapping[str, Any]) -> dict[str, Any]:
    """Append a unique validated channel while preserving existing entries."""
    if not isinstance(project_state, dict):
        raise ChannelValidationError("project_state must be an object")
    channels = project_state.get("channels")
    if channels is None:
        channels = []
        project_state["channels"] = channels
    if not isinstance(channels, list):
        raise ChannelValidationError("project_state.channels must be a list")
    for existing in channels:
        if not isinstance(existing, Mapping):
            raise ChannelValidationError("existing channel entries must be objects")
    normalized = validate_channel(channel)
    channel_id = normalized["channel_id"]
    if any(existing.get("channel_id") == channel_id for existing in channels):
        raise ChannelValidationError("channel_id must be unique")
    channels.append(normalized)
    return normalized


def atomic_write_project_state(path: str | os.PathLike[str], state: Mapping[str, Any]) -> None:
    """Atomically replace project-state JSON using a same-directory temp file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temp_path = stream.name
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, target)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except FileNotFoundError:
                pass
