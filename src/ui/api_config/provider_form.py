"""Framework-independent provider form normalization and validation."""
from __future__ import annotations

from typing import Any, Mapping

from ...api_config.schema import validate_provider


def provider_from_form(values: Mapping[str, Any]) -> dict[str, Any]:
    """Create the contract provider payload from form fields; secrets must be references."""
    provider = {
        "provider_id": values.get("provider_id"),
        "display_name": values.get("display_name"),
        "vendor": values.get("vendor"),
        "source_type": values.get("source_type"),
        "base_url": values.get("base_url"),
        "capability_groups": list(values.get("capability_groups", [])),
        "auth": dict(values.get("auth", {})),
        "models": [dict(model) for model in values.get("models", [])],
        "priority": values.get("priority"),
        "enabled": values.get("enabled"),
    }
    validate_provider(provider)
    return provider
