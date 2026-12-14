from __future__ import annotations

import copy
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "planning" / "contract.md"
FIXTURES = ROOT / "tests" / "contract"
SCHEMA_IDS = {
    "api_config": "https://vide.local/schemas/api_config.json",
    "story_bible": "https://vide.local/schemas/story_bible.json",
    "project_state": "https://vide.local/schemas/project_state.json",
    "chat_intent_payload": "https://vide.local/schemas/chat_intent_payload.json",
}


def _schemas_from_contract() -> dict[str, dict[str, Any]]:
    text = CONTRACT.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    parsed = [json.loads(block) for block in blocks]
    schemas = {schema["title"]: schema for schema in parsed if "$schema" in schema and "$id" in schema}
    assert set(schemas) == set(SCHEMA_IDS), "Contract must define exactly the four runtime schemas"
    for title, schema in schemas.items():
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert schema["$id"] == SCHEMA_IDS[title]
    return schemas


def _resolve_ref(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = schema["$ref"]
    assert ref.startswith("#/$defs/")
    target: Any = root
    for part in ref[2:].split("/"):
        target = target[part.replace("~1", "/").replace("~0", "~")]
    return target


def _validate(value: Any, schema: dict[str, Any], root: dict[str, Any], path: str = "$", *, check_format: bool = False) -> list[str]:
    if "$ref" in schema:
        return _validate(value, _resolve_ref(schema, root), root, path, check_format=check_format)
    errors: list[str] = []
    expected = schema.get("type")
    types = expected if isinstance(expected, list) else [expected]
    type_checks = {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
    }
    if expected is not None and not any(type_checks[t](value) for t in types):
        return [f"{path}: expected {expected}"]
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: const mismatch")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: enum mismatch")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: required")
        properties = schema.get("properties", {})
        for key, child in value.items():
            if key in properties:
                errors.extend(_validate(child, properties[key], root, f"{path}.{key}", check_format=check_format))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{key}: additional property")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors.extend(_validate(child, schema["additionalProperties"], root, f"{path}.{key}", check_format=check_format))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: too few items")
        if schema.get("uniqueItems") and len(value) != len({json.dumps(v, sort_keys=True) for v in value}):
            errors.append(f"{path}: items are not unique")
        if "items" in schema:
            for index, child in enumerate(value):
                errors.extend(_validate(child, schema["items"], root, f"{path}[{index}]", check_format=check_format))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: string too short")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: pattern mismatch")
        if check_format and schema.get("format") == "date-time":
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
                if "T" not in value:
                    raise ValueError("date-time requires time")
            except ValueError:
                errors.append(f"{path}: invalid date-time")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get("minimum", value):
            errors.append(f"{path}: below minimum")
        if value > schema.get("maximum", value):
            errors.append(f"{path}: above maximum")
    return errors


def _validate_cross_contract(data: dict[str, Any], filename: str, story_bible: dict[str, Any] | None = None) -> list[str]:
    errors: list[str] = []
    if filename != "project_state.json":
        return errors
    wizard = data["wizard"]
    chapters = data["chapters"]
    if wizard["min_chapter_words"] != 1501:
        errors.append("wizard.min_chapter_words must be 1501")
    if wizard["voice"]["preview_duration_seconds"] != 30:
        errors.append("wizard.voice.preview_duration_seconds must be 30")
    if data["checkpoint"]["total_chapters"] != wizard["chapter_count"]:
        errors.append("checkpoint.total_chapters must equal wizard.chapter_count")
    chapter_by_index = {chapter["chapter_index"]: chapter for chapter in chapters}
    for chapter in chapters:
        if chapter["status"] == "completed" and chapter["word_count"] < 1501:
            errors.append("completed chapters require word_count >= 1501")
    if story_bible is not None:
        for summary in story_bible["plot_summaries"]:
            chapter = chapter_by_index.get(summary["chapter_index"])
            if chapter and chapter["status"] == "completed" and not summary["stale"] and summary["word_count"] != chapter["word_count"]:
                errors.append("fresh completed chapter summary word_count must match chapter")
        for chapter in chapters:
            if chapter.get("needs_recheck") and not chapter.get("stale"):
                errors.append("needs_recheck chapters must be stale")
    if not wizard["voice"]["preview_accepted"]:
        if data["checkpoint"]["resume_from"]["stage"] == "tts_full":
            errors.append("tts_full requires an accepted preview")
        if any(job.get("reason_code") == "preview_not_accepted" and job["status"] in {"queued", "published"} for job in data["publish_jobs"]):
            errors.append("unaccepted preview cannot queue/publish")
    channels = {channel["channel_id"]: channel for channel in data["channels"]}
    for job in data["publish_jobs"]:
        if job["publish_mode"] == "scheduled" and not job.get("scheduled_at"):
            errors.append("scheduled jobs require scheduled_at")
        if job["publish_mode"] == "immediate" and job["status"] in {"blocked", "needs_review", "draft"}:
            errors.append("blocked/review/draft jobs cannot publish immediately")
        channel = channels.get(job["channel_id"])
        if channel and channel.get("last_published_at") and job.get("reason_code") == "min_interval_violation" and job["status"] != "blocked":
            errors.append("min_interval_violation jobs must be blocked")
    if data["status"] == "publishing" and any(c["status"] != "completed" or c["word_count"] < 1501 for c in chapters):
        errors.append("publishing requires all target chapters completed with >=1501 words")
    return errors


def _assert_valid(data: dict[str, Any], schema: dict[str, Any], filename: str, story_bible: dict[str, Any] | None = None) -> None:
    errors = _validate(data, schema, schema, check_format=True)
    errors.extend(_validate_cross_contract(data, filename, story_bible))
    assert not errors, "; ".join(errors)


def test_all_four_contract_fixtures_validate() -> None:
    schemas = _schemas_from_contract()
    for title, schema in schemas.items():
        filename = f"{title}.json"
        data = json.loads((FIXTURES / filename).read_text(encoding="utf-8"))
        assert data["schema_version"] == "1.0.0"
        story_bible = json.loads((FIXTURES / "story_bible.json").read_text(encoding="utf-8")) if title == "project_state" else None
        _assert_valid(data, schema, filename, story_bible)


def test_schema_requires_draft_2020_12_closed_roots_and_contract_names() -> None:
    schemas = _schemas_from_contract()
    expected_root_fields = {
        "api_config": {"schema_version", "providers", "group_defaults", "checkpoint_policy"},
        "story_bible": {"schema_version", "project_id", "topic", "genres", "world_laws", "characters", "plot_summaries", "continuity_notes"},
        "project_state": {"schema_version", "project_id", "status", "wizard", "checkpoint", "chapters", "channels", "publish_jobs", "platform_rules"},
        "chat_intent_payload": {"schema_version", "conversation_id", "project_id", "user_message", "intent", "routing"},
    }
    for title, schema in schemas.items():
        assert schema["additionalProperties"] is False
        assert expected_root_fields[title] <= set(schema["properties"])
        assert schema["required"] == list(schema["required"])


def test_min_chapter_words_must_equal_1501() -> None:
    schemas = _schemas_from_contract()
    data = json.loads((FIXTURES / "project_state.json").read_text(encoding="utf-8"))
    schema = schemas["project_state"]
    for bad_value in (1500, 1502):
        invalid = copy.deepcopy(data)
        invalid["wizard"]["min_chapter_words"] = bad_value
        assert _validate(invalid, schema, schema, check_format=True)
        assert any("const mismatch" in error for error in _validate(invalid, schema, schema, check_format=True))


def test_preview_duration_must_equal_30() -> None:
    schemas = _schemas_from_contract()
    data = json.loads((FIXTURES / "project_state.json").read_text(encoding="utf-8"))
    schema = schemas["project_state"]
    for bad_value in (29, 31):
        invalid = copy.deepcopy(data)
        invalid["wizard"]["voice"]["preview_duration_seconds"] = bad_value
        assert any("const mismatch" in error for error in _validate(invalid, schema, schema, check_format=True))


def test_completed_chapter_requires_more_than_1500_words() -> None:
    schemas = _schemas_from_contract()
    data = json.loads((FIXTURES / "project_state.json").read_text(encoding="utf-8"))
    schema = schemas["project_state"]
    invalid = copy.deepcopy(data)
    invalid["chapters"][0]["word_count"] = 1500
    errors = _validate(invalid, schema, schema, check_format=True)
    errors.extend(_validate_cross_contract(invalid, "project_state.json"))
    assert any("completed chapters require" in error for error in errors)


def test_additional_properties_and_secret_reference_constraints() -> None:
    schemas = _schemas_from_contract()
    api = json.loads((FIXTURES / "api_config.json").read_text(encoding="utf-8"))
    api["unexpected"] = "not allowed"
    assert _validate(api, schemas["api_config"], schemas["api_config"])
    api = json.loads((FIXTURES / "api_config.json").read_text(encoding="utf-8"))
    api["providers"][0]["auth"]["secret_ref"] = "raw-placeholder-value"
    assert _validate(api, schemas["api_config"], schemas["api_config"])
