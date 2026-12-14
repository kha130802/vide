"""Contract schema extraction, JSON Schema validation, and cross-contract checks."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from src.backend.paths import resolve_resource

SCHEMA_IDS: dict[str, str] = {
    "api_config": "https://vide.local/schemas/api_config.json",
    "story_bible": "https://vide.local/schemas/story_bible.json",
    "project_state": "https://vide.local/schemas/project_state.json",
    "chat_intent_payload": "https://vide.local/schemas/chat_intent_payload.json",
}
SCHEMA_NAMES: tuple[str, ...] = tuple(SCHEMA_IDS.keys())
DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"


def load_contract_schemas(contract_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Extract and verify the 4 runtime JSON Schemas from planning/contract.md."""
    resolved = contract_path if contract_path is not None else resolve_resource("planning/contract.md")
    text = resolved.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    schemas: dict[str, dict[str, Any]] = {}
    for block in blocks:
        parsed = json.loads(block)
        if "$schema" in parsed and "$id" in parsed and "title" in parsed:
            schemas[parsed["title"]] = parsed

    missing = [name for name in SCHEMA_NAMES if name not in schemas]
    if missing:
        raise ValueError(f"Missing schemas in contract.md: {', '.join(missing)}")

    for name in SCHEMA_NAMES:
        schema = schemas[name]
        if schema.get("$schema") != DRAFT_2020_12:
            raise ValueError(f"{name}: unexpected $schema {schema.get('$schema')!r}")
        if schema.get("$id") != SCHEMA_IDS[name]:
            raise ValueError(f"{name}: unexpected $id {schema.get('$id')!r}")
    return {name: schemas[name] for name in SCHEMA_NAMES}


def _resolve_ref(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = schema["$ref"]
    if not ref.startswith("#/$defs/"):
        raise ValueError(f"Unsupported $ref: {ref}")
    target: Any = root
    for part in ref[2:].split("/"):
        target = target[part.replace("~1", "/").replace("~0", "~")]
    return target


def validate_against_schema(
    value: Any,
    schema: dict[str, Any],
    root: dict[str, Any],
    path: str = "$",
    *,
    check_format: bool = True,
) -> list[str]:
    """Validate a JSON value against a draft 2020-12 schema subset."""
    if "$ref" in schema:
        return validate_against_schema(
            value, _resolve_ref(schema, root), root, path, check_format=check_format
        )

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
        errors.append(f"{path}: const mismatch (expected {schema['const']!r}, got {value!r})")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: enum mismatch")

    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: required")
        properties = schema.get("properties", {})
        for key, child in value.items():
            if key in properties:
                errors.extend(
                    validate_against_schema(
                        child, properties[key], root, f"{path}.{key}", check_format=check_format
                    )
                )
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{key}: additional property")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors.extend(
                    validate_against_schema(
                        child,
                        schema["additionalProperties"],
                        root,
                        f"{path}.{key}",
                        check_format=check_format,
                    )
                )

    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: too few items")
        if schema.get("uniqueItems") and len(value) != len(
            {json.dumps(item, sort_keys=True) for item in value}
        ):
            errors.append(f"{path}: items are not unique")
        if "items" in schema:
            for index, child in enumerate(value):
                errors.extend(
                    validate_against_schema(
                        child, schema["items"], root, f"{path}[{index}]", check_format=check_format
                    )
                )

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


def validate_cross_contract(
    schema_name: str,
    data: dict[str, Any],
    story_bible: dict[str, Any] | None = None,
) -> list[str]:
    """Enforce cross-field invariants defined in section 5 of planning/contract.md."""
    errors: list[str] = []
    if schema_name == "chat_intent_payload":
        intent = data.get("intent", {})
        routing = data.get("routing", {})
        if isinstance(intent, dict) and isinstance(routing, dict):
            confidence = intent.get("confidence", 1.0)
            if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) and confidence < 0.5:
                if routing.get("dispatched") or routing.get("dispatched_agents") or routing.get("skip_reason") != "low_confidence":
                    errors.append("low confidence intent must not dispatch and skip_reason must be low_confidence")
        return errors

    if schema_name != "project_state":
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
            errors.append(
                f"chapter {chapter['chapter_index']}: completed chapters require word_count >= 1501"
            )
        if chapter.get("needs_recheck") and not chapter.get("stale"):
            errors.append(f"chapter {chapter['chapter_index']}: needs_recheck chapters must be stale")

    if story_bible is not None:
        for summary in story_bible.get("plot_summaries", []):
            chapter = chapter_by_index.get(summary["chapter_index"])
            if (
                chapter
                and chapter["status"] == "completed"
                and not summary["stale"]
                and summary["word_count"] != chapter["word_count"]
            ):
                errors.append("fresh completed chapter summary word_count must match chapter")

    if not wizard["voice"]["preview_accepted"]:
        if data["checkpoint"]["resume_from"]["stage"] == "tts_full":
            errors.append("tts_full requires an accepted preview")
        if any(
            job.get("reason_code") == "preview_not_accepted" and job["status"] in {"queued", "published"}
            for job in data["publish_jobs"]
        ):
            errors.append("unaccepted preview cannot queue/publish")

    channels = {channel["channel_id"]: channel for channel in data["channels"]}
    for job in data["publish_jobs"]:
        if job["publish_mode"] == "scheduled" and not job.get("scheduled_at"):
            errors.append("scheduled jobs require scheduled_at")
        if job["publish_mode"] == "immediate" and job["status"] in {"blocked", "needs_review", "draft"}:
            errors.append("blocked/review/draft jobs cannot publish immediately")
        channel = channels.get(job["channel_id"])
        if (
            channel
            and channel.get("last_published_at")
            and job.get("reason_code") == "min_interval_violation"
            and job["status"] != "blocked"
        ):
            errors.append("min_interval_violation jobs must be blocked")

    if data["status"] == "publishing" and any(
        c["status"] != "completed" or c["word_count"] < 1501 for c in chapters
    ):
        errors.append("publishing requires all target chapters completed with >=1501 words")

    return errors


def validate_payload_against_contract(
    schema_name: str,
    data: dict[str, Any],
    *,
    schemas: dict[str, dict[str, Any]] | None = None,
    story_bible: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate a parsed JSON object against both JSON Schema and cross-contract rules."""
    loaded = schemas if schemas is not None else load_contract_schemas()
    if schema_name not in loaded:
        return {"ok": False, "schema_name": schema_name, "errors": [f"Unknown schema: {schema_name}"]}
    schema = loaded[schema_name]
    errors = validate_against_schema(data, schema, schema, check_format=True)
    if not errors:
        errors.extend(validate_cross_contract(schema_name, data, story_bible))
    return {
        "ok": len(errors) == 0,
        "schema_name": schema_name,
        "schema_id": schema["$id"],
        "errors": errors,
    }


def validate_json_text(
    schema_name: str,
    raw_json: str,
    *,
    story_bible_raw: str | None = None,
    contract_path: Path | None = None,
) -> dict[str, Any]:
    """Parse raw JSON text and validate it against the named contract schema."""
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return {"ok": False, "schema_name": schema_name, "errors": [f"Invalid JSON: {exc}"]}
    if not isinstance(parsed, dict):
        return {"ok": False, "schema_name": schema_name, "errors": ["Root JSON value must be an object"]}

    story_bible: dict[str, Any] | None = None
    if story_bible_raw:
        try:
            sb_parsed = json.loads(story_bible_raw)
            if isinstance(sb_parsed, dict):
                story_bible = sb_parsed
        except json.JSONDecodeError:
            story_bible = None

    schemas = load_contract_schemas(contract_path)
    return validate_payload_against_contract(schema_name, parsed, schemas=schemas, story_bible=story_bible)


def validate_all_fixtures(
    fixtures_dir: Path | None = None,
    contract_path: Path | None = None,
) -> dict[str, Any]:
    """Validate all 4 contract fixture JSON files."""
    resolved_dir = fixtures_dir if fixtures_dir is not None else resolve_resource("tests/contract")
    schemas = load_contract_schemas(contract_path)

    story_bible_data: dict[str, Any] | None = None
    sb_path = resolved_dir / "story_bible.json"
    if sb_path.exists():
        story_bible_data = json.loads(sb_path.read_text(encoding="utf-8"))

    results: list[dict[str, Any]] = []
    for name in SCHEMA_NAMES:
        fixture_path = resolved_dir / f"{name}.json"
        if not fixture_path.exists():
            results.append(
                {
                    "schema_name": name,
                    "schema_id": SCHEMA_IDS[name],
                    "fixture_path": str(fixture_path),
                    "ok": False,
                    "errors": [f"Fixture file not found: {fixture_path}"],
                }
            )
            continue

        data = json.loads(fixture_path.read_text(encoding="utf-8"))
        outcome = validate_payload_against_contract(
            name,
            data,
            schemas=schemas,
            story_bible=story_bible_data if name == "project_state" else None,
        )
        outcome["fixture_path"] = str(fixture_path)
        results.append(outcome)

    error_count = sum(len(item["errors"]) for item in results)
    return {
        "ok": all(item["ok"] for item in results),
        "results": results,
        "error_count": error_count,
    }
