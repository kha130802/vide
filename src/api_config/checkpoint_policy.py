"""Checkpoint policy defaults and missing-credential outcome."""
from __future__ import annotations

from typing import Any

from .schema import default_checkpoint_policy


def missing_secret_outcome() -> dict[str, Any]:
    return {
        "status": "awaiting_api_config",
        "reason_code": "missing_secret",
        "open_config_ui": True,
    }


def checkpoint_policy_defaults() -> dict[str, bool]:
    return default_checkpoint_policy()
