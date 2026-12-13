from __future__ import annotations

from src.api_config.schema import default_checkpoint_policy, default_group_defaults
from src.api_config.store import check_required_secrets


def configured():
    defaults = default_group_defaults()
    defaults["llm"] = {"active_provider_id": "p-llm", "active_model_id": "m-llm"}
    return {
        "schema_version": "1.0.0",
        "providers": [{
            "provider_id": "p-llm",
            "display_name": "LLM provider",
            "vendor": "vendor",
            "source_type": "official",
            "base_url": "https://example.invalid/api",
            "capability_groups": ["llm"],
            "auth": {"secret_ref": "env:APP_LLM_SECRET", "auth_scheme": "bearer"},
            "models": [{"model_id": "m-llm", "capability_group": "llm", "roles": ["writer"]}],
            "priority": 1,
            "enabled": True,
        }],
        "group_defaults": defaults,
        "checkpoint_policy": default_checkpoint_policy(),
    }


def test_missing_required_secret_returns_contract_ui_outcome():
    outcome = check_required_secrets(configured(), groups=["llm"], environ={})
    assert outcome == {
        "status": "awaiting_api_config",
        "reason_code": "missing_secret",
        "open_config_ui": True,
    }


def test_present_secret_does_not_request_configuration():
    assert check_required_secrets(
        configured(), groups=["llm"], environ={"APP_LLM_SECRET": "resolved-value"}
    ) is None


def test_unconfigured_required_group_requests_configuration():
    assert check_required_secrets(configured(), groups=["tts"], environ={}) == {
        "status": "awaiting_api_config",
        "reason_code": "missing_secret",
        "open_config_ui": True,
    }
