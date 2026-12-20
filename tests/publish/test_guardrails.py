from __future__ import annotations

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.publish.guardrails import evaluate_guardrails
from src.publish.jobs import atomic_write_json, process_publish_job, process_project_state

NOW = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)
CHANNEL = {
    "channel_id": "ch-1", "platform": "youtube", "enabled": True,
    "aspect_ratio_target": "16:9", "max_posts_per_day": 5,
    "posts_count_today": 0, "min_interval_minutes": 0,
    "last_published_at": None, "credentials_ref": "env:CHANNEL_TOKEN",
}
RULE = {
    "platform": "youtube", "allowed_aspect_ratios": ["16:9", "9:16"],
    "max_posts_per_day": 4, "require_ai_label": False,
    "require_fiction_label": False, "block_on_sensitive": False,
    "block_on_copyright_risk": False, "min_interval_minutes": 0,
}
ASSET = {"asset_id": "asset-1", "aspect_ratio": "16:9"}
JOB = {
    "job_id": "job-1", "channel_id": "ch-1", "publish_mode": "immediate",
    "status": "pending_guardrails", "labels": ["ai_generated", "fiction"], "safety_flags": [],
    "asset_id": "asset-1",
}


def result(job=None, channel=None, rule=None, asset=None, **kwargs):
    return evaluate_guardrails(
        job or JOB, [channel or CHANNEL], [rule or RULE], asset or ASSET,
        now=NOW, **kwargs,
    )


def test_aspect_ratio_mismatch_blocks():
    out = result(asset={"aspect_ratio": "4:3"})
    assert (out["status"], out["reason_code"]) == ("blocked", "aspect_ratio_mismatch")


def test_quota_uses_minimum_and_blocks_at_limit():
    ch = {**CHANNEL, "posts_count_today": 4}
    out = result(channel=ch)
    assert (out["status"], out["reason_code"]) == ("blocked", "rate_limit_channel")


def test_min_interval_uses_max_and_blocks_strictly_before_deadline():
    ch = {**CHANNEL, "last_published_at": "2026-12-13T09:00:00Z", "min_interval_minutes": 61}
    rule = {**RULE, "min_interval_minutes": 60}
    out = result(channel=ch, rule=rule)
    assert (out["status"], out["reason_code"]) == ("blocked", "min_interval_violation")


def test_required_ai_and_fiction_labels_block_with_contract_code():
    rule = {**RULE, "require_ai_label": True, "require_fiction_label": True}
    out = result(rule=rule, job={**JOB, "labels": []})
    assert (out["status"], out["reason_code"]) == ("blocked", "content_policy_block")


def test_sensitive_and_copyright_risks_block():
    sensitive = result(rule={**RULE, "block_on_sensitive": True}, job={**JOB, "safety_flags": ["sensitive_content"]})
    copyright = result(rule={**RULE, "block_on_copyright_risk": True}, job={**JOB, "safety_flags": ["copyright_risk"]})
    assert (sensitive["status"], sensitive["reason_code"]) == ("blocked", "sensitive_content")
    assert (copyright["status"], copyright["reason_code"]) == ("blocked", "copyright_risk")


def test_optional_risk_or_optional_label_goes_to_review_and_draft_waits():
    warning = result(job={**JOB, "safety_flags": ["copyright_risk"]})
    missing_optional_label = result(job={**JOB, "labels": []})
    draft = result(job={**JOB, "status": "draft"})
    assert (warning["status"], warning["reason_code"]) == ("needs_review", "guardrail_warning")
    assert (missing_optional_label["status"], missing_optional_label["reason_code"]) == (
        "needs_review", "guardrail_warning"
    )
    assert draft["status"] == "draft"


def test_missing_rule_or_disabled_channel_blocks_fail_closed():
    no_rule = evaluate_guardrails(JOB, [CHANNEL], [], ASSET, now=NOW)
    disabled = result(channel={**CHANNEL, "enabled": False})
    assert no_rule["status"] == disabled["status"] == "blocked"
    assert no_rule["reason_code"] == disabled["reason_code"] == "content_policy_block"


def test_hard_fail_order_prioritizes_aspect_ratio():
    ch = {**CHANNEL, "posts_count_today": 4}
    out = result(channel=ch, asset={"aspect_ratio": "4:3"})
    assert out["reason_code"] == "aspect_ratio_mismatch"


def test_scheduled_requires_valid_timestamp_and_waits_then_executes():
    scheduled = {**JOB, "publish_mode": "scheduled", "scheduled_at": "bad"}
    invalid = result(job=scheduled)
    assert invalid["status"] == "blocked"
    assert "scheduled_at" not in invalid or invalid["scheduled_at"] == "bad"

    scheduled["scheduled_at"] = "2026-12-13T11:00:00Z"
    queued = result(job=scheduled)
    assert queued["status"] == "queued"
    assert "_channel_update" not in queued

    due = process_publish_job(
        {**scheduled, "status": "queued"}, [CHANNEL], [RULE], ASSET,
        now=datetime(2026, 12, 13, 11, 0, tzinfo=timezone.utc), execute_scheduled=True,
    )
    assert due[0]["status"] == "published"
    assert due[1][0]["posts_count_today"] == 1


def test_immediate_publishes_and_updates_channel_only_after_all_checks():
    job, channels = process_publish_job(JOB, [CHANNEL], [RULE], ASSET, now=NOW)
    assert job["status"] == "published"
    assert channels[0]["posts_count_today"] == 1
    assert channels[0]["last_published_at"] == "2026-12-13T10:00:00Z"


def test_no_publish_when_draft_review_blocked_disabled_or_chapters_incomplete():
    for state in ("needs_review", "blocked"):
        out = result(job={**JOB, "status": state}, approved=True)
        assert out["status"] != "published"
    unapproved_draft = result(job={**JOB, "status": "draft"}, approved=False)
    assert unapproved_draft["status"] == "draft"
    approved_draft = result(job={**JOB, "status": "draft"}, approved=True)
    assert approved_draft["status"] == "published"
    disabled = result(channel={**CHANNEL, "enabled": False})
    incomplete = evaluate_guardrails(JOB, [CHANNEL], [RULE], ASSET, now=NOW,
                                     chapters=[{"status": "completed", "word_count": 1500}])
    assert disabled["status"] == incomplete["status"] == "blocked"


def test_missing_or_naive_now_fails_closed():
    naive = evaluate_guardrails(JOB, [CHANNEL], [RULE], ASSET, now=datetime(2026, 12, 13))
    assert naive["status"] == "blocked"


def test_project_state_processing_does_not_mutate_input():
    state = {"channels": [CHANNEL], "platform_rules": [RULE], "publish_jobs": [JOB],
             "chapters": [{"status": "completed", "word_count": 1501}]}
    out = process_project_state(state, {"asset-1": ASSET}, now=NOW)
    assert out["publish_jobs"][0]["status"] == "published"
    assert state["channels"][0]["posts_count_today"] == 0
    assert out["channels"][0]["posts_count_today"] == 1


def test_atomic_write_json_and_replace_failure_preserves_destination(monkeypatch):
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp_dir:
        target = Path(temp_dir) / "state.json"
        target.write_text('{"old":true}', encoding="utf-8")
        _assert_atomic_write_and_replace_failure(target, monkeypatch)


def _assert_atomic_write_and_replace_failure(target, monkeypatch):
    atomic_write_json(target, {"new": True})
    assert json.loads(target.read_text(encoding="utf-8")) == {"new": True}

    import src.publish.jobs.manager as manager
    target.write_text('{"stable":true}', encoding="utf-8")
    def fail_replace(source, destination):
        raise OSError("replace failed")
    monkeypatch.setattr(manager.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        atomic_write_json(target, {"broken": True})
    assert json.loads(target.read_text(encoding="utf-8")) == {"stable": True}
