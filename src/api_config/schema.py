"""Validation helpers for the api_config.json contract."""
from __future__ import annotations

import re
from typing import Any, Mapping

SCHEMA_VERSION = "1.0.0"
CAPABILITY_GROUPS = ("llm", "image_video", "tts", "assistant_chat")
SOURCE_TYPES = ("official", "third_party_gateway")
AUTH_SCHEMES = ("bearer", "header_api_key", "query_api_key")
MODEL_ROLES = (
    "writer", "memory_summary", "orchestrator", "image_gen", "video_gen",
    "tts_preview", "tts_full", "assistant",
)
_SECRET_REF_RE = re.compile(r"^(env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)$")
_ROOT_KEYS = {"schema_version", "updated_at", "providers", "group_defaults", "checkpoint_policy"}
_PROVIDER_KEYS = {
    "provider_id", "display_name", "vendor", "source_type", "base_url",
    "capability_groups", "auth", "models", "priority", "enabled",
}


class ConfigValidationError(ValueError):
    """Raised when configuration does not conform to contract section 1."""


def is_secret_ref(value: Any) -> bool:
    return isinstance(value, str) and _SECRET_REF_RE.fullmatch(value) is not None


def validate_secret_ref(value: Any) -> str:
    if not is_secret_ref(value):
        raise ConfigValidationError("auth.secret_ref must be a valid env: or secretstore: reference")
    return value


def validate_source_type(value: Any) -> str:
    if value not in SOURCE_TYPES:
        raise ConfigValidationError("source_type must be official or third_party_gateway")
    return value


def default_group_defaults() -> dict[str, dict[str, str | None]]:
    return {group: {"active_provider_id": None, "active_model_id": None} for group in CAPABILITY_GROUPS}


def default_checkpoint_policy() -> dict[str, bool]:
    return {
        "on_http_429": True,
        "on_network_error": True,
        "on_credit_exhausted": True,
        "open_config_ui": True,
    }


def _require_keys(obj: Mapping[str, Any], required: set[str], allowed: set[str], where: str) -> None:
    missing = required - obj.keys()
    extra = obj.keys() - allowed
    if missing:
        raise ConfigValidationError(f"{where} missing required fields: {', '.join(sorted(missing))}")
    if extra:
        raise ConfigValidationError(f"{where} has unsupported fields: {', '.join(sorted(extra))}")


def validate_provider(provider: Any) -> None:
    if not isinstance(provider, Mapping):
        raise ConfigValidationError("provider must be an object")
    _require_keys(provider, _PROVIDER_KEYS, _PROVIDER_KEYS, "provider")
    for key in ("provider_id", "display_name", "vendor", "base_url"):
        if not isinstance(provider[key], str) or not provider[key].strip():
            raise ConfigValidationError(f"provider.{key} must be a non-empty string")
    validate_source_type(provider["source_type"])
    groups = provider["capability_groups"]
    if not isinstance(groups, list) or not groups or any(g not in CAPABILITY_GROUPS for g in groups) or len(set(groups)) != len(groups):
        raise ConfigValidationError("provider.capability_groups must be unique valid groups")
    auth = provider["auth"]
    if not isinstance(auth, Mapping):
        raise ConfigValidationError("provider.auth must be an object")
    _require_keys(auth, {"secret_ref", "auth_scheme"}, {"secret_ref", "auth_scheme", "header_name"}, "provider.auth")
    validate_secret_ref(auth["secret_ref"])
    if auth["auth_scheme"] not in AUTH_SCHEMES:
        raise ConfigValidationError("auth.auth_scheme is unsupported")
    if "header_name" in auth and not isinstance(auth["header_name"], str):
        raise ConfigValidationError("auth.header_name must be a string")
    models = provider["models"]
    if not isinstance(models, list):
        raise ConfigValidationError("provider.models must be an array")
    for model in models:
        if not isinstance(model, Mapping):
            raise ConfigValidationError("model must be an object")
        required = {"model_id", "capability_group", "roles"}
        allowed = required | {"supports_seed", "supports_reference_image"}
        _require_keys(model, required, allowed, "model")
        if not isinstance(model["model_id"], str) or not model["model_id"]:
            raise ConfigValidationError("model.model_id must be non-empty")
        if model["capability_group"] not in CAPABILITY_GROUPS:
            raise ConfigValidationError("model.capability_group is unsupported")
        roles = model["roles"]
        if not isinstance(roles, list) or not roles or any(r not in MODEL_ROLES for r in roles) or len(set(roles)) != len(roles):
            raise ConfigValidationError("model.roles must contain unique supported roles")
        for optional in ("supports_seed", "supports_reference_image"):
            if optional in model and not isinstance(model[optional], bool):
                raise ConfigValidationError(f"model.{optional} must be boolean")
    if isinstance(provider["priority"], bool) or not isinstance(provider["priority"], int) or provider["priority"] < 1:
        raise ConfigValidationError("provider.priority must be an integer >= 1")
    if not isinstance(provider["enabled"], bool):
        raise ConfigValidationError("provider.enabled must be boolean")


def validate_config(config: Any) -> dict[str, Any]:
    if not isinstance(config, Mapping):
        raise ConfigValidationError("api_config must be an object")
    _require_keys(config, {"schema_version", "providers", "group_defaults", "checkpoint_policy"}, _ROOT_KEYS, "api_config")
    if config["schema_version"] != SCHEMA_VERSION:
        raise ConfigValidationError("schema_version must be 1.0.0")
    if "updated_at" in config and not isinstance(config["updated_at"], str):
        raise ConfigValidationError("updated_at must be a string")
    providers = config["providers"]
    if not isinstance(providers, list):
        raise ConfigValidationError("providers must be an array")
    for provider in providers:
        validate_provider(provider)
    defaults = config["group_defaults"]
    if not isinstance(defaults, Mapping) or set(defaults) != set(CAPABILITY_GROUPS):
        raise ConfigValidationError("group_defaults must contain exactly the four capability groups")
    for group, value in defaults.items():
        if not isinstance(value, Mapping):
            raise ConfigValidationError(f"group_defaults.{group} must be an object")
        allowed = {"active_provider_id", "active_model_id"}
        if value.keys() - allowed:
            raise ConfigValidationError(f"group_defaults.{group} contains unsupported fields")
        for key in allowed:
            if key in value and value[key] is not None and not isinstance(value[key], str):
                raise ConfigValidationError(f"group_defaults.{group}.{key} must be a string or null")
    policy = config["checkpoint_policy"]
    expected = set(default_checkpoint_policy())
    if not isinstance(policy, Mapping) or set(policy) != expected or any(not isinstance(v, bool) for v in policy.values()):
        raise ConfigValidationError("checkpoint_policy must contain the four boolean contract fields")
    return dict(config)
