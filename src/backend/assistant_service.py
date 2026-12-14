"""Orchestrator routing and floating assistant bridge for the desktop app."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping

from src.agents.orchestrator.router import INTENT_TYPES, Orchestrator, ValidationError
from src.backend.paths import get_writable_data_dir, resolve_resource
from src.ui.assistant.floating import ASSISTANT_SCREENS, render_floating_assistant

DEFAULT_SCREENS: tuple[str, ...] = tuple(sorted(ASSISTANT_SCREENS))
SUPPORTED_INTENTS: tuple[str, ...] = tuple(sorted(INTENT_TYPES))


def build_demo_api_config() -> dict[str, Any]:
    """Return a contract-valid api_config using env references (never raw secrets)."""
    return {
        "schema_version": "1.0.0",
        "updated_at": "2026-12-12T08:00:00Z",
        "providers": [
            {
                "provider_id": "prov_llm_official",
                "display_name": "LLM Official",
                "vendor": "example-llm",
                "source_type": "official",
                "base_url": "https://api.example.com/v1",
                "capability_groups": ["llm", "assistant_chat"],
                "auth": {"secret_ref": "env:LLM_API_KEY", "auth_scheme": "bearer"},
                "models": [
                    {
                        "model_id": "writer-large",
                        "capability_group": "llm",
                        "roles": ["writer", "memory_summary", "orchestrator"],
                    },
                    {
                        "model_id": "assistant-fast",
                        "capability_group": "assistant_chat",
                        "roles": ["assistant_chat"],
                    },
                ],
                "priority": 1,
                "enabled": True,
            }
        ],
        "group_defaults": {
            "llm": {"active_provider_id": "prov_llm_official", "active_model_id": "writer-large"},
            "image_video": {"active_provider_id": None, "active_model_id": None},
            "tts": {"active_provider_id": None, "active_model_id": None},
            "assistant_chat": {"active_provider_id": "prov_llm_official", "active_model_id": "assistant-fast"},
        },
        "checkpoint_policy": {
            "on_http_429": True,
            "on_network_error": True,
            "on_credit_exhausted": True,
            "open_config_ui": True,
        },
    }


def _load_fixture_or_default(filename: str, fallback: dict[str, Any]) -> dict[str, Any]:
    candidate = resolve_resource(f"tests/contract/{filename}")
    if candidate.exists():
        return json.loads(candidate.read_text(encoding="utf-8"))
    return copy.deepcopy(fallback)


def build_demo_project_state() -> dict[str, Any]:
    """Return a valid project_state baseline for interactive desktop routing."""
    fallback: dict[str, Any] = {
        "schema_version": "1.0.0",
        "project_id": "project_demo",
        "status": "wizard",
        "wizard": {
            "current_step": 4,
            "topic": "Cuộc phiêu lưu trên đảo",
            "genres": ["Phiêu lưu"],
            "chapter_count": 1,
            "min_chapter_words": 1501,
            "media_format": "audio_static_image",
            "voice": {
                "voice_id": "voice_demo",
                "gender": "female",
                "style": "kể chuyện",
                "preview_accepted": True,
                "preview_duration_seconds": 30,
                "preview_asset_id": "asset_preview_1",
            },
        },
        "checkpoint": {
            "last_completed_chapter": 1,
            "total_chapters": 1,
            "reason_code": "none",
            "reason_message": "",
            "resume_from": {"stage": "write_chapter", "chapter_index": 1},
            "open_config_ui": False,
            "failed_capability_group": None,
        },
        "chapters": [
            {
                "chapter_index": 1,
                "word_count": 1501,
                "status": "completed",
                "body": "Lan khám phá hòn đảo và tìm thấy bản đồ.",
                "expand_attempts": 0,
                "stale": False,
                "needs_recheck": False,
                "asset_ids": [],
                "stale_asset_ids": [],
            }
        ],
        "channels": [],
        "publish_jobs": [],
        "platform_rules": [],
    }
    return _load_fixture_or_default("project_state.json", fallback)


def build_demo_story_bible() -> dict[str, Any]:
    """Return a valid story_bible baseline for interactive desktop routing."""
    fallback: dict[str, Any] = {
        "schema_version": "1.0.0",
        "project_id": "project_demo",
        "topic": "Cuộc phiêu lưu trên đảo",
        "genres": ["Phiêu lưu"],
        "world_laws": ["Thủy triều đổi chiều lúc bình minh."],
        "characters": [],
        "plot_summaries": [
            {
                "chapter_index": 1,
                "word_count": 1501,
                "summary": "Lan tìm thấy bản đồ trên bờ biển.",
                "updated_at": "2026-12-12T08:00:00Z",
                "stale": False,
            }
        ],
        "continuity_notes": [],
    }
    return _load_fixture_or_default("story_bible.json", fallback)


def get_assistant_mount(screen: str, api_config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Build the floating assistant descriptor for a given screen."""
    config = api_config if api_config is not None else build_demo_api_config()
    return render_floating_assistant(screen, config)


def dispatch_assistant_message(
    user_message: str,
    *,
    intent_type: str = "ask_help",
    confidence: float = 0.92,
    screen: str = "wizard",
    target_ids: Mapping[str, Any] | None = None,
    project_state: dict[str, Any] | None = None,
    story_bible: dict[str, Any] | None = None,
    api_config: Mapping[str, Any] | None = None,
    conversation_id: str = "desktop_demo",
    project_id: str = "project_demo",
    conversation_path: str | Path | None = None,
) -> dict[str, Any]:
    """Route an assistant message through Orchestrator.process without touching repo files."""
    cleaned_message = user_message.strip() or "Xin chào trợ lý"
    config = api_config if api_config is not None else build_demo_api_config()
    state = copy.deepcopy(project_state) if project_state is not None else build_demo_project_state()
    bible = copy.deepcopy(story_bible) if story_bible is not None else build_demo_story_bible()

    if intent_type == "fix_failed_step" and state.get("checkpoint", {}).get("resume_from", {}).get("stage") == "idle":
        state["checkpoint"]["resume_from"]["stage"] = "write_chapter"

    resolved_target_ids = dict(target_ids or {})
    if intent_type in {"edit_character", "edit_world", "expand_chapter"} and "chapter_index" not in resolved_target_ids:
        resolved_target_ids["chapter_index"] = 1
    if intent_type == "change_media_format" and "media_format" not in resolved_target_ids:
        resolved_target_ids["media_format"] = "video_ai"

    handled_by: list[str] = []

    def _make_handler(name: str):
        def _handler(**kwargs: Any) -> None:
            handled_by.append(name)

        return _handler

    handlers = {
        module: _make_handler(module)
        for module in ("writer", "memory", "tts", "media", "publish", "api_config", "assistant")
    }

    destination = (
        Path(conversation_path)
        if conversation_path is not None
        else get_writable_data_dir() / f"{conversation_id}.json"
    )

    try:
        orchestrator = Orchestrator.from_api_config(config, handlers)
        mount = orchestrator.assistant_mount(screen)
        payload = orchestrator.process(
            conversation_id=conversation_id,
            project_id=project_id,
            user_message=cleaned_message,
            inferred_intent={
                "intent_type": intent_type,
                "target_ids": resolved_target_ids,
                "confidence": confidence,
            },
            project_state=state,
            handler_context={"screen": screen},
            story_bible=bible,
            conversation_path=destination,
        )
    except (ValidationError, ValueError) as exc:
        return {
            "ok": False,
            "error": str(exc),
            "payload": None,
            "assistant_mount": None,
            "handled_by": handled_by,
        }

    return {
        "ok": True,
        "error": None,
        "payload": payload,
        "assistant_mount": mount,
        "handled_by": handled_by,
        "conversation_path": str(destination),
    }
