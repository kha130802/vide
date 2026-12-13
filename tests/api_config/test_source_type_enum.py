from __future__ import annotations

import pytest

from src.api_config.schema import ConfigValidationError, default_checkpoint_policy, default_group_defaults, validate_provider
from src.ui.api_config.provider_form import provider_from_form


def form_values(source_type="official"):
    return {
        "provider_id": "provider-a",
        "display_name": "Provider A",
        "vendor": "vendor-a",
        "source_type": source_type,
        "base_url": "https://example.invalid/api",
        "capability_groups": ["llm"],
        "auth": {"secret_ref": "secretstore:workspace.account", "auth_scheme": "bearer"},
        "models": [{"model_id": "model-a", "capability_group": "llm", "roles": ["writer"]}],
        "priority": 1,
        "enabled": True,
    }


@pytest.mark.parametrize("source_type", ["official", "third_party_gateway"])
def test_form_accepts_contract_source_types(source_type):
    assert provider_from_form(form_values(source_type))["source_type"] == source_type


@pytest.mark.parametrize("source_type", ["gateway", "third_party", "", None])
def test_form_rejects_non_contract_source_types(source_type):
    with pytest.raises(ConfigValidationError):
        provider_from_form(form_values(source_type))


def test_provider_rejects_invalid_auth_scheme_and_group():
    provider = provider_from_form(form_values())
    provider["auth"]["auth_scheme"] = "unsupported"
    with pytest.raises(ConfigValidationError):
        validate_provider(provider)
