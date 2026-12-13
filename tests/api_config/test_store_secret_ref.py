from __future__ import annotations

import json

import pytest

from src.api_config.schema import ConfigValidationError, default_checkpoint_policy, default_group_defaults
from src.api_config.secret_ref import MissingSecretError, resolve_secret_ref
from src.api_config.store import load_config, save_config


def valid_config(secret_ref: str = "env:APP_TEST_SECRET") -> dict:
    return {
        "schema_version": "1.0.0",
        "providers": [{
            "provider_id": "provider-a",
            "display_name": "Provider A",
            "vendor": "vendor-a",
            "source_type": "official",
            "base_url": "https://example.invalid/api",
            "capability_groups": ["llm"],
            "auth": {"secret_ref": secret_ref, "auth_scheme": "bearer"},
            "models": [{"model_id": "model-a", "capability_group": "llm", "roles": ["writer"]}],
            "priority": 1,
            "enabled": True,
        }],
        "group_defaults": default_group_defaults(),
        "checkpoint_policy": default_checkpoint_policy(),
    }


def test_store_persists_only_secret_reference_and_round_trips(tmp_path):
    path = tmp_path / "api_config.json"
    config = valid_config()
    save_config(path, config)

    content = path.read_text(encoding="utf-8")
    assert "env:APP_TEST_SECRET" in content
    assert "resolved-value" not in content
    assert json.loads(content) == config
    assert load_config(path) == config


def test_resolver_supports_environment_and_secretstore_reference():
    assert resolve_secret_ref("env:APP_TEST_SECRET", environ={"APP_TEST_SECRET": "resolved-value"}) == "resolved-value"
    assert resolve_secret_ref(
        "secretstore:workspace.account",
        secretstore_getter=lambda alias: "stored-value" if alias == "workspace.account" else None,
    ) == "stored-value"


def test_resolver_missing_reference_does_not_expose_secret_value():
    with pytest.raises(MissingSecretError):
        resolve_secret_ref("env:APP_TEST_SECRET", environ={})


def test_rejects_raw_or_malformed_secret_reference():
    with pytest.raises(ConfigValidationError):
        save_config(tmp_path_config(), valid_config("plain-value"))


def tmp_path_config():
    # Deliberately use a relative destination; validation must fail before any write.
    return "api_config-validation-only.json"


def test_failed_replace_preserves_previous_valid_file(tmp_path, monkeypatch):
    path = tmp_path / "api_config.json"
    original = valid_config()
    save_config(path, original)

    def fail_replace(_source, _target):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("src.api_config.store.os.replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        save_config(path, valid_config("secretstore:workspace.account"))
    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert list(tmp_path.glob("*.tmp")) == []
