from __future__ import annotations

import json
from pathlib import Path

from src.backend import api_config_service


def test_image_api_profiles_round_trip_separately_from_legacy_llm_config(tmp_path: Path, monkeypatch) -> None:
    api_config_path = tmp_path / "api_config.json"
    legacy_llm_config = {
        "schema_version": "1.0.0",
        "providers": [{
            "provider_id": "official_anthropic",
            "vendor": "anthropic",
            "source_type": "official",
            "base_url": "https://api.anthropic.com/v1",
            "capability_groups": ["llm"],
            "auth": {"secret_ref": "env:LEGACY_LLM_KEY", "auth_scheme": "bearer"},
            "models": [{"model_id": "claude-test", "capability_group": "llm", "roles": ["writer"]}],
            "priority": 1,
            "enabled": True,
        }],
        "group_defaults": {"llm": {"active_provider_id": "official_anthropic", "active_model_id": "claude-test"}},
        "checkpoint_policy": {"mode": "atomic"},
        "legacy_extension": {"keep": True},
    }
    api_config_path.write_text(json.dumps(legacy_llm_config), encoding="utf-8")
    keychain_values: dict[str, str] = {}

    def fake_store(value: str, *, service: str = "vide.desktop.api") -> str:
        keychain_values[service] = value
        return "secretstore:image-test-alias"

    def fake_resolve(secret_ref: str) -> str | None:
        if secret_ref == "env:IMAGE_OFFICIAL_TEST":
            return "official-image-secret"
        if secret_ref == "secretstore:image-test-alias":
            return keychain_values.get("vide.desktop.api")
        return None

    monkeypatch.setattr(api_config_service, "_put_credential_in_os_store", fake_store)
    monkeypatch.setattr(api_config_service, "resolve_secret_ref", fake_resolve)

    official = api_config_service.save_image_api_config(
        "official", provider="openai", base_url="", api_key="env:IMAGE_OFFICIAL_TEST",
        model="gpt-image-test", aspect_ratio="16:9", config_path=api_config_path,
    )
    assert official["ok"] is True

    third_party_key = "image-key-only-in-memory"
    third_party = api_config_service.save_image_api_config(
        "third_party", provider="openai_compatible", base_url="https://images.example/v1",
        api_key=third_party_key, model="custom-image-model", aspect_ratio="9:16",
        size="1024x1792", config_path=api_config_path,
    )
    assert third_party["ok"] is True

    image_path = tmp_path / "image_api_config.json"
    stored = api_config_service.load_image_api_configs(config_path=api_config_path)
    assert stored["active_mode"] == "third_party"
    assert stored["official"] == {
        "provider": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key_ref": "env:IMAGE_OFFICIAL_TEST",
        "model": "gpt-image-test",
        "aspect_ratio": "16:9",
        "size": "",
    }
    assert stored["third_party"] == {
        "provider": "openai_compatible",
        "base_url": "https://images.example/v1",
        "api_key_ref": "secretstore:image-test-alias",
        "model": "custom-image-model",
        "aspect_ratio": "9:16",
        "size": "1024x1792",
    }
    assert image_path.is_file()
    image_text = image_path.read_text(encoding="utf-8")
    assert third_party_key not in image_text
    assert '"api_key"' not in image_text

    active_third_party = api_config_service.get_active_image_api_config(config_path=api_config_path)
    assert active_third_party == {
        "mode": "third_party",
        "provider": "openai_compatible",
        "base_url": "https://images.example/v1",
        "api_key": third_party_key,
        "model": "custom-image-model",
        "aspect_ratio": "9:16",
    }

    assert api_config_service.set_active_image_api_mode("official", config_path=api_config_path)
    active_official = api_config_service.get_active_image_api_config(config_path=api_config_path)
    assert active_official == {
        "mode": "official",
        "provider": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": "official-image-secret",
        "model": "gpt-image-test",
        "aspect_ratio": "16:9",
    }
    assert json.loads(api_config_path.read_text(encoding="utf-8")) == legacy_llm_config


def test_legacy_image_provider_is_migrated_without_changing_shared_api_config(tmp_path: Path) -> None:
    api_config_path = tmp_path / "api_config.json"
    original = {
        "schema_version": "1.0.0",
        "providers": [{
            "provider_id": "desktop_image_genai", "display_name": "Legacy image",
            "vendor": "custom_image", "source_type": "third_party_gateway",
            "base_url": "https://legacy-images.example/v1", "capability_groups": ["image_video"],
            "auth": {"secret_ref": "env:LEGACY_IMAGE_KEY", "auth_scheme": "bearer"},
            "models": [{"model_id": "legacy-image-model", "capability_group": "image_video", "roles": ["image_gen"]}],
            "priority": 3, "enabled": True,
        }],
    }
    api_config_path.write_text(json.dumps(original), encoding="utf-8")

    migrated = api_config_service.load_image_api_configs(config_path=api_config_path)

    assert migrated["active_mode"] == "third_party"
    assert migrated["third_party"]["provider"] == "openai_compatible"
    assert migrated["third_party"]["base_url"] == "https://legacy-images.example/v1"
    assert migrated["third_party"]["api_key_ref"] == "env:LEGACY_IMAGE_KEY"
    assert migrated["third_party"]["model"] == "legacy-image-model"
    assert json.loads(api_config_path.read_text(encoding="utf-8")) == original


def test_image_api_connection_checks_models_with_browser_user_agent_and_http_detail(monkeypatch) -> None:
    import io
    import urllib.error
    import urllib.request

    captured: dict[str, object] = {}

    def reject_get(request, timeout):
        captured["url"] = request.full_url
        captured["user_agent"] = request.get_header("User-agent")
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b"blocked by gateway"))

    monkeypatch.setattr(urllib.request, "urlopen", reject_get)
    result = api_config_service.check_image_api_connection(
        "third_party", provider="openai_compatible", base_url="https://images.example/v1/images/generations",
        api_key="env:TEST_IMAGE_KEY",
    )

    assert captured["url"] == "https://images.example/v1/models"
    assert captured["user_agent"] == "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    assert result["ok"] is False
    assert "HTTP 403" in result["error"]
    assert "blocked by gateway" in result["error"]


def test_image_api_config_rejects_invalid_values_without_changing_saved_profiles(tmp_path: Path) -> None:
    api_config_path = tmp_path / "api_config.json"
    saved = api_config_service.save_image_api_config(
        "official", provider="replicate", base_url="", api_key="env:REPLICATE_IMAGE_TEST",
        model="black-forest-labs/flux-test", aspect_ratio="1:1", config_path=api_config_path,
    )
    assert saved["ok"] is True
    before = (tmp_path / "image_api_config.json").read_text(encoding="utf-8")

    rejected = api_config_service.save_image_api_config(
        "third_party", provider="openai_compatible", base_url="file:///tmp/not-http",
        api_key="env:THIRD_PARTY_IMAGE_TEST", model="bad-url", aspect_ratio="16:9",
        config_path=api_config_path,
    )
    assert rejected["ok"] is False
    assert (tmp_path / "image_api_config.json").read_text(encoding="utf-8") == before
    assert api_config_service.get_active_image_api_config(config_path=api_config_path)["provider"] == "replicate"
