"""Framework-independent helpers for the four-group defaults panel."""
from __future__ import annotations

from typing import Any, Mapping

from ...api_config.schema import CAPABILITY_GROUPS, ConfigValidationError, default_group_defaults


def normalize_group_defaults(values: Mapping[str, Any] | None = None) -> dict[str, dict[str, str | None]]:
    """Return all four contract keys, filling omitted groups with null selections."""
    result = default_group_defaults()
    if values is None:
        return result
    extra = set(values) - set(CAPABILITY_GROUPS)
    if extra:
        raise ConfigValidationError("Unsupported capability group in group_defaults")
    for group, raw in values.items():
        if not isinstance(raw, Mapping):
            raise ConfigValidationError(f"group_defaults.{group} must be an object")
        unknown = set(raw) - {"active_provider_id", "active_model_id"}
        if unknown:
            raise ConfigValidationError(f"group_defaults.{group} contains unsupported fields")
        normalized: dict[str, str | None] = {}
        for key in ("active_provider_id", "active_model_id"):
            value = raw.get(key)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ConfigValidationError(f"group_defaults.{group}.{key} must be non-empty string or null")
            normalized[key] = value
        result[group] = normalized
    return result
