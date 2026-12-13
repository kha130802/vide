"""Validated, atomic persistence for api_config.json."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable

from .checkpoint_policy import missing_secret_outcome
from .schema import (
    ConfigValidationError,
    default_checkpoint_policy,
    default_group_defaults,
    validate_config,
)
from .secret_ref import MissingSecretError, resolve_secret_ref


def empty_config() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "providers": [],
        "group_defaults": default_group_defaults(),
        "checkpoint_policy": default_checkpoint_policy(),
    }


def load_config(path: str | os.PathLike[str]) -> dict[str, Any]:
    config_path = Path(path)
    if not config_path.exists():
        return empty_config()
    with config_path.open("r", encoding="utf-8") as stream:
        loaded = json.load(stream)
    return validate_config(loaded)


def save_config(path: str | os.PathLike[str], config: dict[str, Any]) -> None:
    validated = validate_config(config)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=target.parent,
            prefix=f".{target.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = stream.name
            json.dump(validated, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        temporary = None
        # Persist the directory entry where the platform supports directory fsync.
        if hasattr(os, "O_DIRECTORY"):
            descriptor = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def check_required_secrets(
    config: dict[str, Any],
    *,
    groups: tuple[str, ...] | list[str] | None = None,
    environ: dict[str, str] | None = None,
    secretstore_getter: Callable[[str], str | None] | None = None,
) -> dict[str, Any] | None:
    """Return the contract missing-secret outcome if an active required group lacks a secret."""
    validated = validate_config(config)
    required_groups = tuple(groups) if groups is not None else tuple(validated["group_defaults"])
    provider_by_id = {p["provider_id"]: p for p in validated["providers"]}
    for group in required_groups:
        if group not in validated["group_defaults"]:
            raise ConfigValidationError(f"Unknown capability group: {group}")
        default = validated["group_defaults"][group]
        provider_id = default.get("active_provider_id")
        model_id = default.get("active_model_id")
        if provider_id is None and model_id is None:
            return missing_secret_outcome()
        provider = provider_by_id.get(provider_id)
        if provider is None or not provider["enabled"] or group not in provider["capability_groups"]:
            return missing_secret_outcome()
        if model_id is not None and not any(m["model_id"] == model_id and m["capability_group"] == group for m in provider["models"]):
            return missing_secret_outcome()
        try:
            resolve_secret_ref(provider["auth"]["secret_ref"], environ=environ, secretstore_getter=secretstore_getter)
        except MissingSecretError:
            return missing_secret_outcome()
    return None
