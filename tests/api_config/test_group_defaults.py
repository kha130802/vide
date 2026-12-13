from __future__ import annotations

import pytest

from src.api_config.schema import CAPABILITY_GROUPS, ConfigValidationError, default_checkpoint_policy, default_group_defaults, validate_config
from src.ui.api_config.group_defaults_panel import normalize_group_defaults


def test_defaults_panel_always_returns_exact_four_groups():
    result = normalize_group_defaults({"tts": {"active_provider_id": "p-tts", "active_model_id": "m-tts"}})
    assert set(result) == {"llm", "image_video", "tts", "assistant_chat"}
    assert result["tts"] == {"active_provider_id": "p-tts", "active_model_id": "m-tts"}
    assert result["llm"] == {"active_provider_id": None, "active_model_id": None}


def test_default_config_passes_and_has_all_contract_groups():
    config = {
        "schema_version": "1.0.0",
        "providers": [],
        "group_defaults": default_group_defaults(),
        "checkpoint_policy": default_checkpoint_policy(),
    }
    validate_config(config)
    assert tuple(config["group_defaults"]) == CAPABILITY_GROUPS


def test_defaults_panel_rejects_unknown_group_and_extra_fields():
    with pytest.raises(ConfigValidationError):
        normalize_group_defaults({"unsupported": {}})
    with pytest.raises(ConfigValidationError):
        normalize_group_defaults({"llm": {"selected": "x"}})
