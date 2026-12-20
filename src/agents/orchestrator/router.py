"""Schema-strict assistant intent routing with allowlisted side effects.

User-controlled text is passed to the classifier as data and is never appended
or interpolated into system instructions.
"""
from __future__ import annotations

from datetime import datetime
import copy
import hashlib
import re
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping

from src.ui.assistant.floating import assistant_mounts

INTENT_MODULE = {
    "edit_character": "memory",
    "edit_world": "memory",
    "change_voice": "tts",
    "change_channel": "publish",
    "change_api_config": "api_config",
    "ask_help": "assistant",
    "expand_chapter": "writer",
    "change_media_format": "media",
}
INTENT_TYPES = {*INTENT_MODULE, "fix_failed_step"}
TARGET_MODULES = {"writer", "memory", "tts", "media", "publish", "api_config", "assistant"}
STAGE_MODULE = {
    "write_chapter": "writer", "expand_chapter": "writer",
    "memory_update": "memory", "voice_preview": "tts", "tts_full": "tts",
    "image_gen": "media", "video_gen": "media", "publish": "publish",
}


class ValidationError(ValueError):
    """Input payload or model inference is outside contract."""


def _validate_target_ids(target_ids: Any) -> None:
    if not isinstance(target_ids, dict):
        raise ValidationError("intent.target_ids must be an object")
    for key, value in target_ids.items():
        if not isinstance(key, str) or not (value is None or isinstance(value, (str, int)) and not isinstance(value, bool)):
            raise ValidationError("intent.target_ids values must be string, integer, or null")


def _module_for(intent: Mapping[str, Any], project_state: Mapping[str, Any]) -> str | None:
    kind = intent["intent_type"]
    if kind != "fix_failed_step":
        return INTENT_MODULE[kind]
    checkpoint = project_state.get("checkpoint")
    resume_from = checkpoint.get("resume_from") if isinstance(checkpoint, Mapping) else None
    stage = resume_from.get("stage") if isinstance(resume_from, Mapping) else None
    return STAGE_MODULE.get(stage)


def _has_required_chapter_anchor(kind: str, target_ids: Mapping[str, Any]) -> bool:
    if kind not in {"edit_character", "edit_world", "expand_chapter"}:
        return True
    index = target_ids.get("chapter_index")
    return isinstance(index, int) and not isinstance(index, bool) and index >= 1


def validate_payload(payload: Mapping[str, Any]) -> None:
    """Validate contract schema subset and strict intent/module mapping."""
    if not isinstance(payload, Mapping):
        raise ValidationError("payload must be an object")
    allowed_top = {"schema_version", "conversation_id", "project_id", "user_message", "created_at", "intent", "routing"}
    if set(payload) - allowed_top:
        raise ValidationError("payload contains additional properties")
    required_top = {"schema_version", "conversation_id", "project_id", "user_message", "intent", "routing"}
    if required_top - set(payload):
        raise ValidationError("payload is missing required properties")
    if payload.get("schema_version") != "1.0.0":
        raise ValidationError("unsupported schema_version")
    for field in ("conversation_id", "project_id", "user_message"):
        if not isinstance(payload.get(field), str) or not payload[field]:
            raise ValidationError(f"{field} must be a non-empty string")
    value = payload.get("created_at")
    if not isinstance(value, str):
        raise ValidationError("created_at must be date-time")
    # JSON Schema date-time is RFC 3339: time and explicit UTC offset are required.
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value):
        raise ValidationError("created_at must be date-time")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone required")
    except ValueError as exc:
        raise ValidationError("created_at must be date-time") from exc

    intent = payload["intent"]
    if not isinstance(intent, Mapping) or set(intent) != {"intent_type", "target_module", "target_ids", "confidence"}:
        raise ValidationError("intent has invalid shape")
    kind = intent.get("intent_type")
    module = intent.get("target_module")
    if kind not in INTENT_TYPES:
        raise ValidationError("invalid intent_type")
    if module not in TARGET_MODULES:
        raise ValidationError("invalid target_module")
    if kind != "fix_failed_step" and INTENT_MODULE.get(kind) != module:
        raise ValidationError("intent_type and target_module mapping mismatch")
    _validate_target_ids(intent.get("target_ids"))
    confidence = intent.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        raise ValidationError("confidence must be between 0 and 1")

    routing = payload["routing"]
    if not isinstance(routing, Mapping):
        raise ValidationError("routing must be an object")
    allowed_routing = {"orchestrator_model_ref", "dispatched_agents", "dispatched", "skip_reason"}
    required_routing = {"orchestrator_model_ref", "dispatched_agents", "dispatched"}
    if set(routing) - allowed_routing or required_routing - set(routing):
        raise ValidationError("routing has invalid shape")
    if not isinstance(routing["orchestrator_model_ref"], str):
        raise ValidationError("orchestrator_model_ref must be a string")
    if not isinstance(routing["dispatched_agents"], list) or not all(isinstance(x, str) for x in routing["dispatched_agents"]):
        raise ValidationError("dispatched_agents must be a string array")
    if not isinstance(routing["dispatched"], bool):
        raise ValidationError("dispatched must be boolean")
    if "skip_reason" in routing and routing["skip_reason"] is not None and not isinstance(routing["skip_reason"], str):
        raise ValidationError("skip_reason must be string or null")
    if intent["confidence"] < 0.5:
        if (routing["dispatched"] or routing["dispatched_agents"]
                or routing.get("skip_reason") != "low_confidence"):
            raise ValidationError("low confidence routing must not dispatch")
    elif kind in {"edit_character", "edit_world", "expand_chapter"} and not _has_required_chapter_anchor(
            kind, intent["target_ids"]):
        if routing["dispatched"] or routing["dispatched_agents"] or routing.get("skip_reason") != "chapter_anchor_required":
            raise ValidationError("missing chapter anchor must not dispatch")
    elif not routing["dispatched"]:
        if routing.get("skip_reason") not in {"handler_unavailable", "story_bible_unavailable", "chapter_anchor_required", "validation_error", "invalid_screen_context"} or routing["dispatched_agents"]:
            raise ValidationError("undispatched route must explain unavailable destination")
    elif kind == "edit_character" and routing["dispatched_agents"] not in (["memory"], ["memory", "writer"]):
        raise ValidationError("dispatched_agents do not match edit_character mapping")
    elif kind == "fix_failed_step" and not routing["dispatched_agents"]:
        raise ValidationError("dispatched fix_failed_step requires a target agent")
    elif kind != "fix_failed_step" and kind != "edit_character" and routing["dispatched_agents"] != [INTENT_MODULE[kind]]:
        raise ValidationError("dispatched_agents do not match intent mapping")
    elif routing["dispatched_agents"] and routing["dispatched_agents"] not in ([module], ["memory", "writer"] if kind == "edit_character" else [module]):
        raise ValidationError("dispatched_agents do not match target_module")


def build_payload(
    *, conversation_id: str, project_id: str, user_message: str,
    inferred_intent: Mapping[str, Any], orchestrator_model_ref: str,
    project_state: Mapping[str, Any], created_at: str | None = None,
) -> dict[str, Any]:
    """Build canonical payload, deriving module and routing rather than trusting inference."""
    if set(inferred_intent) != {"intent_type", "target_ids", "confidence"}:
        raise ValidationError("model intent must contain only intent_type, target_ids, confidence")
    kind = inferred_intent.get("intent_type")
    target_ids = inferred_intent.get("target_ids")
    confidence = inferred_intent.get("confidence")
    if kind not in INTENT_TYPES:
        raise ValidationError("invalid intent_type")
    _validate_target_ids(target_ids)
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        raise ValidationError("confidence must be between 0 and 1")

    module = _module_for(inferred_intent, project_state)
    if kind == "fix_failed_step" and module is None:
        raise ValidationError("cannot route missing or idle resume stage")
    missing_anchor = confidence >= 0.5 and not _has_required_chapter_anchor(kind, target_ids)
    if kind == "change_media_format" and target_ids.get("media_format") not in {"video_ai", "audio_static_image"}:
        raise ValidationError("invalid media_format")
    agents = [] if confidence < 0.5 or missing_anchor else ([module] if module else [])
    routing: dict[str, Any] = {
        "orchestrator_model_ref": orchestrator_model_ref,
        "dispatched_agents": agents,
        "dispatched": bool(agents),
    }
    if confidence < 0.5:
        routing["skip_reason"] = "low_confidence"
    elif missing_anchor:
        routing["skip_reason"] = "chapter_anchor_required"
    intent = {
        "intent_type": kind,
        "target_module": module or INTENT_MODULE.get(kind, "assistant"),
        "target_ids": dict(target_ids),
        "confidence": confidence,
    }
    timestamp = created_at if created_at is not None else datetime.now().astimezone().isoformat(timespec="seconds")
    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "conversation_id": conversation_id,
        "project_id": project_id,
        "user_message": user_message,
        "created_at": timestamp,
        "intent": intent,
        "routing": routing,
    }
    validate_payload(payload)
    return payload


def _default_conversation_path(conversation_id: str) -> Path:
    """Store default conversation state under the app's writable data directory."""
    from src.backend.paths import get_writable_data_dir

    digest = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()
    return get_writable_data_dir() / "conversations" / f"chat-intent-{digest}.json"


def _mark_unavailable(payload: dict[str, Any], reason: str) -> None:
    payload["routing"]["dispatched"] = False
    payload["routing"]["dispatched_agents"] = []
    payload["routing"]["skip_reason"] = reason


def atomic_write_json(path: str | os.PathLike[str], value: Any) -> None:
    """Persist a JSON payload atomically using a sibling temporary file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                         prefix=f".{target.name}.", suffix=".tmp", delete=False) as handle:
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


class Orchestrator:
    """Routes validated assistant intent to explicitly allowlisted handlers."""

    def __init__(self, *, assistant_chat_model_ref: str, orchestrator_model_ref: str,
                 handlers: Mapping[str, Callable[..., Any]]):
        self.assistant_chat_model_ref = assistant_chat_model_ref
        self.orchestrator_model_ref = orchestrator_model_ref
        self.handlers = dict(handlers)

    @staticmethod
    def _default_conversation_path(conversation_id: str) -> Path:
        """Stable per-conversation file in the user's writable workspace."""
        return _default_conversation_path(conversation_id)

    def assistant_mount(self, screen: str) -> dict[str, Any]:
        """Resolve the active assistant shell mount for a screen context."""
        config = {"group_defaults": {"assistant_chat": {"active_provider_id": None,
                                                          "active_model_id": None}}}
        if self.assistant_chat_model_ref and ":" in self.assistant_chat_model_ref:
            provider, model = self.assistant_chat_model_ref.split(":", 1)
            config["group_defaults"]["assistant_chat"] = {
                "active_provider_id": provider, "active_model_id": model}
        return assistant_mounts(screen, config)

    @classmethod
    def from_api_config(cls, api_config: Mapping[str, Any], handlers: Mapping[str, Callable[..., Any]]) -> "Orchestrator":
        defaults = api_config.get("group_defaults", {})
        assistant = defaults.get("assistant_chat", {})
        llm = defaults.get("llm", {})
        providers = api_config.get("providers", [])
        assistant_ref = _resolve_model_ref(assistant, providers, required=True)
        orchestrator_ref = _resolve_orchestrator_ref(llm, providers)
        return cls(assistant_chat_model_ref=assistant_ref, orchestrator_model_ref=orchestrator_ref, handlers=handlers)

    def process(self, *, conversation_id: str, project_id: str, user_message: str,
                inferred_intent: Mapping[str, Any], project_state: dict[str, Any],
                created_at: str | None = None, handler_context: Mapping[str, Any] | None = None,
                story_bible: dict[str, Any] | None = None,
                story_bible_path: str | os.PathLike[str] | None = None,
                conversation_path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
        timestamp = created_at if created_at is not None else datetime.now().astimezone().isoformat(timespec="seconds")
        destination = Path(conversation_path) if conversation_path is not None else self._default_conversation_path(conversation_id)
        story_bible_error: Exception | None = None
        if story_bible is None and story_bible_path is not None:
            try:
                with Path(story_bible_path).open("r", encoding="utf-8") as handle:
                    story_bible = json.load(handle)
                if (not isinstance(story_bible, dict)
                        or not isinstance(story_bible.get("plot_summaries", []), list)):
                    raise ValueError("story bible has an invalid shape")
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
                story_bible_error = exc
                story_bible = None
        try:
            payload = build_payload(
                conversation_id=conversation_id, project_id=project_id, user_message=user_message,
                inferred_intent=inferred_intent, orchestrator_model_ref=self.orchestrator_model_ref,
                project_state=project_state, created_at=timestamp,
            )
        except ValidationError:
            # Preserve schema-valid, non-dispatch records on malformed inference.
            # AC/contract require every sub-threshold confidence to use exactly
            # low_confidence, even when other classifier fields are malformed.
            try:
                inferred_confidence = inferred_intent.get("confidence")
            except AttributeError:
                inferred_confidence = None
            fallback_confidence = (inferred_confidence if isinstance(inferred_confidence, (int, float))
                                   and not isinstance(inferred_confidence, bool)
                                   and 0 <= inferred_confidence <= 1 else 0.0)
            payload = build_payload(
                conversation_id=conversation_id, project_id=project_id, user_message=user_message,
                inferred_intent={"intent_type": "ask_help", "target_ids": {}, "confidence": fallback_confidence},
                orchestrator_model_ref=self.orchestrator_model_ref,
                project_state=project_state,
            )
            if fallback_confidence >= 0.5:
                _mark_unavailable(payload, "validation_error")
        kind = payload["intent"]["intent_type"]
        module = payload["intent"]["target_module"]
        context = dict(handler_context or {})
        screen = context.pop("screen", "wizard")
        screen_error: ValueError | None = None
        try:
            context["assistant_mount"] = self.assistant_mount(screen)
        except ValueError as exc:
            # Save the user turn before reporting invalid screen context.
            screen_error = exc
        handler = self.handlers.get(module)
        rewrite_writer = None

        if payload["routing"]["dispatched"]:
            if screen_error is not None:
                _mark_unavailable(payload, "invalid_screen_context")
            elif handler is None:
                _mark_unavailable(payload, "handler_unavailable")
            elif kind in {"edit_character", "edit_world", "expand_chapter"} and (
                    story_bible is None or not isinstance(story_bible.get("plot_summaries", []), list)):
                # Never pretend that downstream plot summaries were invalidated
                # when their distinct contract artifact is unavailable or malformed.
                _mark_unavailable(payload, "story_bible_unavailable")
            elif kind == "edit_character" and context.get("rewrite_required"):
                context["rewrite_requested"] = True
                context["require_recheck_confirmation"] = True
                if context.get("recheck_confirmed") is True:
                    rewrite_writer = self.handlers.get("writer")
                    if rewrite_writer is None:
                        _mark_unavailable(payload, "handler_unavailable")
                    else:
                        payload["routing"]["dispatched_agents"] = ["memory", "writer"]
            validate_payload(payload)

        # Persist every user message before any return path or side effect.
        atomic_write_json(destination, payload)
        if screen_error is not None:
            raise screen_error
        if story_bible_error is not None and kind in {"edit_character", "edit_world", "expand_chapter"}:
            _mark_unavailable(payload, "story_bible_unavailable")
            validate_payload(payload)
            atomic_write_json(destination, payload)
        if not payload["routing"]["dispatched"]:
            return payload

        handler_state = copy.deepcopy(project_state) if kind == "ask_help" else project_state
        if kind == "change_voice" and handler_state is project_state:
            _mark_voice_assets_stale(project_state)
            voice = project_state.setdefault("wizard", {}).setdefault("voice", {})
            voice["preview_accepted"] = False
            voice["preview_asset_id"] = None
            project_state["status"] = "awaiting_voice_preview"
        elif kind == "change_media_format" and handler_state is project_state:
            media_format = inferred_intent["target_ids"].get("media_format")
            _mark_media_assets_stale(project_state, media_format)
            _apply_media_format(project_state, media_format)
        elif kind in {"edit_character", "edit_world", "expand_chapter"} and handler_state is project_state:
            _mark_downstream_stale(project_state, int(inferred_intent["target_ids"]["chapter_index"]), story_bible)
            if story_bible_path is not None:
                atomic_write_json(story_bible_path, story_bible)
        if kind == "change_api_config" and handler_state is project_state:
            group = inferred_intent["target_ids"].get("capability_group")
            if group is not None and group not in {"llm", "image_video", "tts", "assistant_chat"}:
                raise ValidationError("invalid capability_group")
            checkpoint = project_state.setdefault("checkpoint", {})
            checkpoint["open_config_ui"] = True
            if group is not None:
                checkpoint["failed_capability_group"] = group

        handler_kwargs = {"payload": payload, "project_state": handler_state,
                          "user_data": {"message": user_message}, "context": context}
        if story_bible is not None and kind in {"edit_character", "edit_world", "expand_chapter"}:
            handler_kwargs["story_bible"] = story_bible
        handler(**handler_kwargs)
        if rewrite_writer is not None:
            rewrite_writer(**handler_kwargs)
        if kind in {"edit_character", "edit_world", "expand_chapter"} and handler_state is project_state:
            anchor = int(inferred_intent["target_ids"]["chapter_index"])
            for chapter in project_state.get("chapters", []):
                if chapter.get("chapter_index") == anchor:
                    chapter["stale"] = False
                    chapter["needs_recheck"] = False
        validate_payload(payload)
        atomic_write_json(destination, payload)
        if story_bible_path is not None and story_bible is not None and kind in {"edit_character", "edit_world", "expand_chapter"}:
            atomic_write_json(story_bible_path, story_bible)
        return payload


def _resolve_model_ref(group: Mapping[str, Any], providers: list[Mapping[str, Any]], *, required: bool) -> str:
    provider_id, model_id = group.get("active_provider_id"), group.get("active_model_id")
    if not provider_id or not model_id:
        if required:
            raise ValidationError("assistant_chat model is not configured")
        return ""
    for provider in providers:
        if provider.get("provider_id") != provider_id or not provider.get("enabled"):
            continue
        for model in provider.get("models", []):
            if model.get("model_id") == model_id and model.get("capability_group") == "assistant_chat":
                return f"{provider_id}:{model_id}"
    raise ValidationError("assistant_chat model reference is not available")


def _resolve_orchestrator_ref(group: Mapping[str, Any], providers: list[Mapping[str, Any]]) -> str:
    provider_id, model_id = group.get("active_provider_id"), group.get("active_model_id")
    for provider in providers:
        if provider.get("provider_id") != provider_id or not provider.get("enabled"):
            continue
        for model in provider.get("models", []):
            if (model.get("model_id") == model_id and model.get("capability_group") == "llm"
                    and "orchestrator" in model.get("roles", [])):
                return f"{provider_id}:{model_id}"
    raise ValidationError("configured llm model does not have orchestrator role")


def _add_stale(chapter: dict[str, Any], asset_ids: list[str]) -> None:
    existing = chapter.setdefault("stale_asset_ids", [])
    for asset_id in asset_ids:
        if asset_id and asset_id not in existing:
            existing.append(asset_id)



def _mark_voice_assets_stale(project_state: dict[str, Any]) -> list[str]:
    wizard = project_state.get("wizard", {})
    voice = wizard.get("voice", {})
    old_preview = voice.get("preview_asset_id")
    stale = [old_preview] if old_preview else []
    chapters = project_state.get("chapters", [])
    for index, chapter in enumerate(chapters):
        assets = list(chapter.get("asset_ids", []))
        if index == 0 and old_preview:
            assets.append(old_preview)
        _add_stale(chapter, assets)
        stale.extend(chapter.get("asset_ids", []))
    return stale


def _mark_downstream_stale(project_state: dict[str, Any], anchor: int,
                           story_bible: dict[str, Any] | None) -> None:
    for chapter in project_state.get("chapters", []):
        if chapter.get("chapter_index", 0) >= anchor:
            _add_stale(chapter, list(chapter.get("asset_ids", [])))
        if chapter.get("chapter_index", 0) > anchor:
            chapter["stale"] = True
            chapter["needs_recheck"] = True
    # The bible is a separate runtime artifact; never look for it in project_state.
    if story_bible is not None:
        for summary in story_bible.get("plot_summaries", []):
            if summary.get("chapter_index", 0) > anchor:
                summary["stale"] = True


def _mark_media_assets_stale(project_state: dict[str, Any], new_format: Any) -> None:
    old_format = project_state.get("wizard", {}).get("media_format")
    if old_format == new_format:
        return
    chapters = project_state.get("chapters", [])
    extras = list(project_state.get("all_media_asset_ids", []))
    if old_format == "audio_static_image" and project_state.get("static_image_asset_id"):
        extras.append(project_state["static_image_asset_id"])
    if chapters:
        _add_stale(chapters[0], extras)
    for chapter in chapters:
        _add_stale(chapter, list(chapter.get("asset_ids", [])))
        if chapter.get("asset_ids"):
            chapter["stale"] = True
    if old_format == "audio_static_image" and new_format != "audio_static_image":
        project_state["static_image_asset_id"] = None
    elif old_format != "audio_static_image" and new_format == "audio_static_image":
        project_state["static_image_asset_id"] = None


def _apply_media_format(project_state: dict[str, Any], new_format: Any) -> None:
    if new_format not in {"video_ai", "audio_static_image"}:
        raise ValidationError("invalid media_format")
    project_state.setdefault("wizard", {})["media_format"] = new_format
    # Appearance locking is handled by the media module from the story bible;
    # project_state has no such property in contract schema.
