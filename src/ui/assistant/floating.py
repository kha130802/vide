"""Framework-neutral mount/configuration model for the always-visible assistant."""
from __future__ import annotations

from typing import Any, Mapping

ASSISTANT_SCREENS = frozenset({"wizard", "api_config", "channels", "generation_progress"})
SCREEN_CONTEXT = {
    "wizard": "wizard",
    "api_config": "api_config",
    "channels": "channels",
    "generation_progress": "generation_progress",
}


def assistant_model_ref(api_config: Mapping[str, Any]) -> str | None:
    """Return configured group_defaults.assistant_chat provider/model reference."""
    defaults = api_config.get("group_defaults", {})
    group = defaults.get("assistant_chat", {}) if isinstance(defaults, Mapping) else {}
    provider = group.get("active_provider_id") if isinstance(group, Mapping) else None
    model = group.get("active_model_id") if isinstance(group, Mapping) else None
    if not provider or not model:
        return None
    return f"{provider}:{model}"


def render_floating_assistant(screen: str, api_config: Mapping[str, Any]) -> dict[str, Any]:
    """Render-ready floating assistant descriptor for every required view."""
    if screen not in ASSISTANT_SCREENS:
        raise ValueError("screen is outside the assistant shell scope")
    return {"visible": True, "position": "floating", "screen": screen,
            "screen_context": SCREEN_CONTEXT[screen],
            "model_ref": assistant_model_ref(api_config)}


def assistant_mounts(screen: str, api_config: Mapping[str, Any]) -> dict[str, Any]:
    """Backward-compatible mount API backed by the render helper."""
    return render_floating_assistant(screen, api_config)
