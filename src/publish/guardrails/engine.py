"""Deterministic platform guardrail evaluation.

All supplied metadata is treated as untrusted data. This module does not build
or invoke prompts; it only compares structured values.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

BLOCKED_STATUSES = {"draft", "needs_review", "blocked"}


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _blocked(job: dict[str, Any], reason_code: str) -> dict[str, Any]:
    result = dict(job)
    result["status"] = "blocked"
    result["reason_code"] = reason_code
    return result


def evaluate_guardrails(
    job: Mapping[str, Any],
    channels: list[Mapping[str, Any]],
    platform_rules: list[Mapping[str, Any]],
    asset: Mapping[str, Any] | None,
    *,
    now: datetime | None = None,
    chapters: list[Mapping[str, Any]] | None = None,
    approved: bool = False,
    execute_scheduled: bool = False,
) -> dict[str, Any]:
    """Evaluate one job and return a new job object; inputs are not mutated.

    ``execute_scheduled`` signals that the scheduler is running at/after the
    scheduled instant. Only then can a valid scheduled job be published.
    ``approved`` is required to move a draft to guardrail evaluation.
    """
    result = dict(job)
    status = result.get("status")
    if status == "queued" and result.get("publish_mode") == "scheduled" and execute_scheduled:
        status = "pending_guardrails"
        result["status"] = status
    if status == "draft" and approved:
        status = "pending_guardrails"
        result["status"] = status
    if status not in {"pending_guardrails", "draft"}:
        return result
    # These states require explicit human intervention; this evaluator must
    # never implicitly turn them into a publishable state.
    if status in BLOCKED_STATUSES:
        return result

    channel_id = result.get("channel_id")
    channel = next((c for c in channels if c.get("channel_id") == channel_id), None)
    if channel is None:
        return _blocked(result, "content_policy_block")
    if not channel.get("enabled", False):
        return _blocked(result, "content_policy_block")

    rule = next((r for r in platform_rules if r.get("platform") == channel.get("platform")), None)
    if rule is None:
        return _blocked(result, "content_policy_block")

    # Hard-fail order is defined in spec §6.2 and task AC.
    ratio = asset.get("aspect_ratio") if isinstance(asset, Mapping) else None
    if (ratio is None or ratio != channel.get("aspect_ratio_target")
            or ratio not in rule.get("allowed_aspect_ratios", [])):
        return _blocked(result, "aspect_ratio_mismatch")

    try:
        posts_today = channel["posts_count_today"]
        daily_limit = min(channel["max_posts_per_day"], rule["max_posts_per_day"])
    except (KeyError, TypeError):
        return _blocked(result, "content_policy_block")
    if isinstance(posts_today, bool) or isinstance(daily_limit, bool) or posts_today >= daily_limit:
        return _blocked(result, "rate_limit_channel")

    try:
        min_interval = max(channel["min_interval_minutes"], rule["min_interval_minutes"])
    except (KeyError, TypeError):
        return _blocked(result, "content_policy_block")
    last_published = _parse_datetime(channel.get("last_published_at"))
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return _blocked(result, "content_policy_block")
    if min_interval > 0 and last_published is not None and current.astimezone(timezone.utc) < last_published + timedelta(minutes=min_interval):
        return _blocked(result, "min_interval_violation")

    labels = set(result.get("labels", []))
    if (rule.get("require_ai_label") and "ai_generated" not in labels) or (
        rule.get("require_fiction_label") and "fiction" not in labels
    ):
        return _blocked(result, "content_policy_block")

    flags = set(result.get("safety_flags", []))
    sensitive_flags = {"sensitive", "sensitive_content", "violence", "adult_content"}
    if rule.get("block_on_sensitive") and flags.intersection(sensitive_flags):
        return _blocked(result, "sensitive_content")
    if rule.get("block_on_copyright_risk") and "copyright_risk" in flags:
        return _blocked(result, "copyright_risk")

    # Contract §5.13 blocks publishing if any target chapter is incomplete or empty.
    if chapters is not None and (not chapters or any(
        chapter.get("status") != "completed" or chapter.get("word_count", 0) < 1501
        for chapter in chapters
    )):
        return _blocked(result, "content_policy_block")

    # Optional-risk signals require human review when the corresponding block
    # policy is disabled. Missing optional labels are also review warnings.
    optional_warning = bool(flags.intersection(sensitive_flags) and not rule.get("block_on_sensitive"))
    optional_warning = optional_warning or bool("copyright_risk" in flags and not rule.get("block_on_copyright_risk"))
    optional_warning = optional_warning or bool(
        not rule.get("require_ai_label") and "ai_generated" not in labels
    )
    optional_warning = optional_warning or bool(
        not rule.get("require_fiction_label") and "fiction" not in labels
    )
    optional_warning = optional_warning or bool(result.get("optional_warning", False))
    if optional_warning:
        result["status"] = "needs_review"
        result["reason_code"] = "guardrail_warning"
        return result

    mode = result.get("publish_mode")
    if mode == "scheduled":
        scheduled_at = _parse_datetime(result.get("scheduled_at"))
        if scheduled_at is None:
            return _blocked(result, "content_policy_block")
        result["status"] = "queued"
        result["reason_code"] = "none"
        if not execute_scheduled or current.astimezone(timezone.utc) < scheduled_at:
            return result
    elif mode != "immediate":
        return _blocked(result, "content_policy_block")
    elif status in BLOCKED_STATUSES:
        return result
    else:
        result["status"] = "queued"
        result["reason_code"] = "none"

    # Publish only after all checks and only for immediate or due scheduled jobs.
    if result.get("status") == "queued":
        result["status"] = "published"
        result["reason_code"] = "none"
        result["_channel_update"] = {
            "channel_id": channel_id,
            "posts_count_today": posts_today + 1,
            "last_published_at": current.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
    return result
