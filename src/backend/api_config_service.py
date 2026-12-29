"""Safe desktop API configuration persistence using secret references only."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.api_config.schema import (
    ConfigValidationError,
    default_checkpoint_policy,
    default_group_defaults,
    validate_config,
)
from src.backend.paths import get_writable_data_dir

_CONFIG_LOCK = threading.RLock()
_SECRET_REF = re.compile(r"(?:env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)\Z")
_OFFICIAL = {
    "Claude": {"vendor": "anthropic", "base_url": "https://api.anthropic.com/v1", "models": ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2")},
    "Gemini": {"vendor": "google", "base_url": "https://generativelanguage.googleapis.com/v1beta", "models": ("gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon", "gemini-3.5-flash-lite")},
    "GPT": {"vendor": "openai", "base_url": "https://api.openai.com/v1", "models": ("gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna")},
}
LLM_PROTOCOLS = ("openai_chat_completions", "anthropic_messages")

# IDs known to be obsolete or non-canonical in previous desktop releases.
# They are stripped when importing persisted provider metadata; users can still
# add a current custom model from the dropdown explicitly.
_DEPRECATED_MODEL_IDS = frozenset({
    "claude-3-7-sonnet", "claude-3-5-haiku", "claude-3-opus",
    "claude-3-5-sonnet", "claude-3-haiku", "claude-2.1", "claude-2.0",
    "gemini-2.0-flash", "gemini-1.5-pro", "gemini-1.5-flash", "gemini-2.5-pro", "gemini-2.5-flash",
    "gpt-4.1", "gpt-4.1-mini", "gpt-4o", "gpt-4o-mini", "gpt-4-turbo", "gpt-4", "o3-mini",
    "writer-large", "assistant-fast",
})


def is_deprecated_model_id(model_id: Any) -> bool:
    """Whether an ID from an old built-in catalog must be discarded."""
    return str(model_id or "").strip().lower() in _DEPRECATED_MODEL_IDS


def official_llms() -> dict[str, dict[str, Any]]:
    """Return the built-in LLM catalog, copied to prevent caller mutation."""
    return {name: {**meta, "models": tuple(meta["models"])} for name, meta in _OFFICIAL.items()}


def normalize_official_model_ids(vendor: str, model_ids: Any) -> list[str]:
    """Keep canonical built-ins and explicitly marked custom models only.

    Legacy persisted providers did not mark custom IDs, so unknown IDs from
    those files are dropped rather than resurrected in the model picker.
    """
    catalog = next((meta["models"] for meta in _OFFICIAL.values() if meta["vendor"] == vendor), ())
    result: list[str] = []
    for item in model_ids if isinstance(model_ids, list) else []:
        if isinstance(item, dict):
            model_id = str(item.get("model_id") or "").strip()
            is_custom = item.get("is_custom") is True
        else:
            model_id, is_custom = str(item or "").strip(), False
        if not model_id or (is_deprecated_model_id(model_id) and not is_custom):
            continue
        if model_id not in catalog and not is_custom:
            continue
        if model_id not in result:
            result.append(model_id)
    return result


def _put_credential_in_os_store(value: str, *, service: str = "vide.desktop.api") -> str | None:
    """Store a pasted credential in the OS keychain; return an opaque reference.

    The keyring package is optional at runtime. If unavailable or unavailable
    backend, fail closed instead of writing credentials to a config file.
    """
    alias = f"api-{uuid.uuid4().hex}"
    try:
        import keyring
        backend = keyring.get_keyring()
        if backend.priority > 0:
            keyring.set_password(service, alias, value)
            return f"secretstore:{alias}"
    except Exception:
        pass
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class CREDENTIALW(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        blob = value.encode("utf-16-le")
        buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        credential = CREDENTIALW(
            0, 1, f"VideDesktop:{alias}", None, wintypes.FILETIME(), len(blob),
            buffer, 2, 0, None, None, "VideDesktop",
        )
        advapi = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        cred_write = advapi.CredWriteW
        cred_write.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
        cred_write.restype = wintypes.BOOL
        if not cred_write(ctypes.byref(credential), 0):
            return None
        return f"secretstore:{alias}"
    except Exception:
        return None


def resolve_secret_ref(secret_ref: str) -> str | None:
    """Resolve an environment/keychain ref in memory; never logs or persists its value."""
    ref = str(secret_ref or "").strip()
    if not _SECRET_REF.fullmatch(ref):
        return None
    if ref.startswith("env:"):
        return os.environ.get(ref[4:]) or None
    alias = ref[len("secretstore:"):]
    try:
        import keyring
        value = keyring.get_password("vide.desktop.api", alias)
        if value:
            return value
    except Exception:
        pass
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class CREDENTIALW(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]
        credential_ptr = ctypes.POINTER(CREDENTIALW)()
        advapi = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        read = advapi.CredReadW
        read.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
        read.restype = wintypes.BOOL
        if not read(f"VideDesktop:api-{alias.removeprefix('api-')}", 1, 0, ctypes.byref(credential_ptr)):
            return None
        try:
            credential = credential_ptr.contents
            raw = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
            return raw.decode("utf-16-le")
        finally:
            advapi.CredFree(credential_ptr)
    except Exception:
        return None


def _ui_meta_path(config_path: Path) -> Path:
    return config_path.with_name(f"{config_path.stem}_ui_meta.json")


def load_provider_ui_meta(config_path: Path | None = None) -> dict[str, Any]:
    """Load UI-only metadata (selected model, custom model IDs) kept outside api_config.json."""
    target = _ui_meta_path(config_path or (get_writable_data_dir() / "api_config.json"))
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                "selected_models": data.get("selected_models") if isinstance(data.get("selected_models"), dict) else {},
                "custom_models": data.get("custom_models") if isinstance(data.get("custom_models"), dict) else {},
                "llm_protocols": data.get("llm_protocols") if isinstance(data.get("llm_protocols"), dict) else {},
                "llm_settings": data.get("llm_settings") if isinstance(data.get("llm_settings"), dict) else {},
            }
    except (OSError, ValueError, TypeError):
        pass
    return {"selected_models": {}, "custom_models": {}, "llm_protocols": {}, "llm_settings": {}}


def _save_provider_ui_meta(
    config_path: Path,
    *,
    provider_id: str | None = None,
    selected_model_id: str | None = None,
    vendor: str | None = None,
    custom_model_ids: list[str] | None = None,
    llm_protocol: str | None = None,
    llm_settings: dict[str, Any] | None = None,
) -> None:
    meta = load_provider_ui_meta(config_path)
    if provider_id and selected_model_id:
        meta["selected_models"][provider_id] = selected_model_id
    if vendor and custom_model_ids is not None:
        meta["custom_models"][vendor] = sorted({str(m).strip() for m in custom_model_ids if str(m).strip()})
    if provider_id and llm_protocol in LLM_PROTOCOLS:
        meta["llm_protocols"][provider_id] = llm_protocol
    elif provider_id:
        meta["llm_protocols"].pop(provider_id, None)
    if provider_id and isinstance(llm_settings, dict):
        meta.setdefault("llm_settings", {}).setdefault(provider_id, {}).update(dict(llm_settings))
    _atomic_write_json(_ui_meta_path(config_path), meta)


def _strip_ui_fields_from_provider(provider: dict[str, Any]) -> tuple[dict[str, Any], str | None, list[str]]:
    clean = dict(provider)
    selected = clean.pop("selected_model_id", None)
    selected_id = str(selected).strip() if isinstance(selected, str) and selected.strip() else None
    raw_models = clean.get("models")
    custom_ids: list[str] = []
    if isinstance(raw_models, list):
        clean_models: list[Any] = []
        for item in raw_models:
            if isinstance(item, dict):
                copy_item = dict(item)
                is_custom = copy_item.pop("is_custom", False) is True
                model_id = str(copy_item.get("model_id") or "").strip()
                if is_custom and model_id:
                    custom_ids.append(model_id)
                clean_models.append(copy_item)
            else:
                clean_models.append(item)
        clean["models"] = clean_models
    return clean, selected_id, custom_ids


def save_api_selection(provider_id: str, model_id: str, models: list[dict[str, Any]], *, config_path: Path | None = None) -> bool:
    """Persist selected model and the custom catalog without replacing other providers."""
    target = config_path or (get_writable_data_dir() / "api_config.json")
    with _CONFIG_LOCK:
        try:
            current = json.loads(target.read_text(encoding="utf-8"))
            providers = current.get("providers", [])
            provider = next((item for item in providers if item.get("provider_id") == provider_id), None)
            if not provider:
                return False
            valid_models = [dict(item) for item in models if isinstance(item, dict) and str(item.get("model_id", "")).strip()]
            if model_id not in [item["model_id"] for item in valid_models]:
                return False
            clean_provider, _old_sel, custom_ids = _strip_ui_fields_from_provider({**provider, "models": valid_models})
            current["providers"] = [
                _strip_ui_fields_from_provider(item)[0] if item.get("provider_id") != provider_id else clean_provider
                for item in providers
            ]
            group = next(iter(clean_provider.get("capability_groups", [])), "llm")
            defaults = default_group_defaults()
            if isinstance(current.get("group_defaults"), dict):
                defaults.update({k: v for k, v in current["group_defaults"].items() if k in defaults})
            defaults[group] = {"active_provider_id": provider_id, "active_model_id": model_id}
            current["group_defaults"] = defaults
            if not isinstance(current.get("checkpoint_policy"), dict):
                current["checkpoint_policy"] = default_checkpoint_policy()
            current["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            validate_config(current)
            _atomic_write_json(target, current)
            _save_provider_ui_meta(
                target,
                provider_id=provider_id,
                selected_model_id=model_id,
                vendor=str(clean_provider.get("vendor") or ""),
                custom_model_ids=custom_ids,
            )
            return True
        except (OSError, ValueError, TypeError, ConfigValidationError):
            return False


def save_llm_protocol(provider_id: str, protocol: str, *, config_path: Path | None = None) -> bool:
    """Persist provider protocol in UI metadata, outside the api_config contract."""
    if not provider_id or protocol not in LLM_PROTOCOLS:
        return False
    target = config_path or (get_writable_data_dir() / "api_config.json")
    with _CONFIG_LOCK:
        meta = load_provider_ui_meta(target)
        meta["llm_protocols"][provider_id] = protocol
        try:
            _atomic_write_json(_ui_meta_path(target), meta)
            return True
        except OSError:
            return False


def get_llm_protocol(provider_id: str, *, config_path: Path | None = None) -> str | None:
    """Return a saved provider protocol, if one was selected in the UI."""
    protocol = load_provider_ui_meta(config_path or (get_writable_data_dir() / "api_config.json"))[
        "llm_protocols"
    ].get(provider_id)
    return protocol if protocol in LLM_PROTOCOLS else None


def get_llm_settings(provider_id: str, model_id: str = "", *, config_path: Path | None = None) -> dict[str, Any]:
    """Load UI-only runtime settings saved for one provider/profile and model."""
    values = load_provider_ui_meta(config_path or (get_writable_data_dir() / "api_config.json"))[
        "llm_settings"
    ].get(provider_id, {})
    if not isinstance(values, dict):
        return {}
    selected = values.get(str(model_id), {}) if model_id else values
    return dict(selected) if isinstance(selected, dict) else {}


def save_llm_settings(provider_id: str, settings: dict[str, Any], *, model_id: str = "",
                      config_path: Path | None = None) -> bool:
    """Persist effort and timeout controls without changing the API contract."""
    target = config_path or (get_writable_data_dir() / "api_config.json")
    clean = dict(settings)
    effort = str(clean.get("effort", "") or "")
    if effort not in {"", "minimal", "low", "medium", "high"}:
        return False
    try:
        connect_timeout = max(15, min(30, int(clean.get("connect_timeout", 20))))
        raw_read_timeout = clean.get("read_timeout")
        read_timeout = (None if raw_read_timeout in (None, "") else
                        max(300, min(3600, int(raw_read_timeout))))
        raw_max_tokens = clean.get("max_tokens")
        max_tokens = (None if raw_max_tokens in (None, "") else
                      max(1024, min(128000, int(raw_max_tokens))))
    except (TypeError, ValueError):
        return False
    clean.update(effort=effort, connect_timeout=connect_timeout, read_timeout=read_timeout,
                 max_tokens=max_tokens, stream=bool(clean.get("stream", True)))
    with _CONFIG_LOCK:
        meta = load_provider_ui_meta(target)
        settings_by_provider = meta.setdefault("llm_settings", {})
        if model_id:
            provider_settings = settings_by_provider.setdefault(provider_id, {})
            if not isinstance(provider_settings, dict):
                provider_settings = {}
                settings_by_provider[provider_id] = provider_settings
            provider_settings[str(model_id)] = clean
        else:
            settings_by_provider[provider_id] = clean
        try:
            _atomic_write_json(_ui_meta_path(target), meta)
            return True
        except OSError:
            return False


def _atomic_write_json(target: Path, data: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temp_name = stream.name
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        max_attempts = 5
        for attempt in range(max_attempts):
            try:
                os.replace(temp_name, target)
                temp_name = None
                return
            except PermissionError:
                if attempt >= max_attempts - 1:
                    raise
                time.sleep(0.02 + 0.01 * attempt)
    finally:
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


_IMAGE_API_MODES = ("official", "third_party")
_IMAGE_ASPECT_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4")
_OFFICIAL_IMAGE_PROVIDERS = {
    "openai": "https://api.openai.com/v1",
    "fal_ai": "https://fal.run",
    "replicate": "https://api.replicate.com/v1",
    "gemini_imagen": "https://generativelanguage.googleapis.com/v1beta",
}


def _image_api_config_path(config_path: Path | None = None) -> Path:
    """Return the standalone image API file, never the LLM/TTS contract file."""
    source = Path(config_path) if config_path is not None else get_writable_data_dir() / "api_config.json"
    return source.with_name("image_api_config.json")


def _default_image_api_configs() -> dict[str, Any]:
    return {
        "active_mode": "official",
        "official": {
            "provider": "openai", "base_url": _OFFICIAL_IMAGE_PROVIDERS["openai"],
            "api_key_ref": "", "model": "", "aspect_ratio": "16:9", "size": "",
        },
        "third_party": {
            "provider": "openai_compatible", "base_url": "",
            "api_key_ref": "", "model": "", "aspect_ratio": "16:9", "size": "",
        },
    }


def _normalize_image_api_configs(data: Any) -> dict[str, Any]:
    result = _default_image_api_configs()
    if not isinstance(data, dict):
        return result
    if data.get("active_mode") in _IMAGE_API_MODES:
        result["active_mode"] = data["active_mode"]
    for mode in _IMAGE_API_MODES:
        saved = data.get(mode)
        if not isinstance(saved, dict):
            continue
        branch = result[mode]
        for key in ("provider", "base_url", "api_key_ref", "model", "aspect_ratio", "size"):
            value = saved.get(key)
            if isinstance(value, str):
                branch[key] = value.strip()
        if branch["aspect_ratio"] not in _IMAGE_ASPECT_RATIOS:
            branch["aspect_ratio"] = "16:9"
        if mode == "official":
            if branch["provider"] not in _OFFICIAL_IMAGE_PROVIDERS:
                branch["provider"] = "openai"
            branch["base_url"] = _OFFICIAL_IMAGE_PROVIDERS[branch["provider"]]
        elif branch["provider"] not in {"openai_compatible", "custom_endpoint"}:
            branch["provider"] = "openai_compatible"
    return result


def _migrate_legacy_image_api_config(target: Path, config_path: Path | None) -> dict[str, Any] | None:
    """Copy a legacy image provider into the new namespace without changing api_config.json."""
    source = Path(config_path) if config_path is not None else get_writable_data_dir() / "api_config.json"
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    providers = data.get("providers", []) if isinstance(data, dict) else []
    legacy = next((
        item for item in providers
        if isinstance(item, dict) and item.get("provider_id") == "desktop_image_genai"
    ), None) if isinstance(providers, list) else None
    if legacy is None:
        return None
    auth = legacy.get("auth", {})
    secret_ref = str(auth.get("secret_ref", "")).strip() if isinstance(auth, dict) else ""
    if not _SECRET_REF.fullmatch(secret_ref):
        secret_ref = ""
    models = legacy.get("models", [])
    model = str(models[0].get("model_id", "")) if isinstance(models, list) and models and isinstance(models[0], dict) else ""
    migrated = _default_image_api_configs()
    migrated["active_mode"] = "third_party"
    legacy_url = str(legacy.get("base_url", "")).strip()
    try:
        from urllib.parse import urlsplit
        parsed_legacy_url = urlsplit(legacy_url)
        if parsed_legacy_url.scheme.lower() not in {"http", "https"} or not parsed_legacy_url.hostname:
            return None
        _ = parsed_legacy_url.port
    except (ValueError, UnicodeError):
        return None
    migrated["third_party"].update({
        "provider": "openai_compatible",
        "base_url": legacy_url,
        "api_key_ref": secret_ref,
        "model": model,
    })
    try:
        with _CONFIG_LOCK:
            if not target.exists():
                _atomic_write_json(target, migrated)
    except OSError:
        pass
    return migrated


def load_image_api_configs(*, config_path: Path | None = None) -> dict[str, Any]:
    """Load image profiles and non-destructively migrate any legacy image provider."""
    target = _image_api_config_path(config_path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        migrated = _migrate_legacy_image_api_config(target, config_path)
        return _normalize_image_api_configs(migrated) if migrated is not None else _default_image_api_configs()
    except (OSError, ValueError, TypeError):
        return _default_image_api_configs()
    return _normalize_image_api_configs(data)


def set_active_image_api_mode(mode: str, *, config_path: Path | None = None) -> bool:
    """Select the independent image API profile without touching LLM/TTS config."""
    if mode not in _IMAGE_API_MODES:
        return False
    target = _image_api_config_path(config_path)
    with _CONFIG_LOCK:
        if target.exists():
            try:
                data = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                return False
        else:
            data = _migrate_legacy_image_api_config(target, config_path) or _default_image_api_configs()
        normalized = _normalize_image_api_configs(data)
        normalized["active_mode"] = mode
        try:
            _atomic_write_json(target, normalized)
            return True
        except OSError:
            return False


def save_image_api_config(
    mode: str,
    *,
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    aspect_ratio: str,
    size: str = "",
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Safely save one image API profile in image_api_config.json."""
    if mode not in _IMAGE_API_MODES:
        return {"ok": False, "error": "Chế độ API ảnh không hợp lệ."}
    provider_value = str(provider or "").strip()
    model_value = str(model or "").strip()
    ratio_value = str(aspect_ratio or "").strip()
    if not model_value:
        return {"ok": False, "error": "Model ảnh không được để trống."}
    if ratio_value not in _IMAGE_ASPECT_RATIOS:
        return {"ok": False, "error": "Tỷ lệ ảnh không hợp lệ."}
    if mode == "official":
        if provider_value not in _OFFICIAL_IMAGE_PROVIDERS:
            return {"ok": False, "error": "Provider ảnh chính hãng không được hỗ trợ."}
        url_value = _OFFICIAL_IMAGE_PROVIDERS[provider_value]
    else:
        url_value = str(base_url or "").strip()
        if provider_value not in {"openai_compatible", "custom_endpoint"}:
            return {"ok": False, "error": "Kiểu endpoint ảnh bên thứ 3 không hợp lệ."}
        try:
            from urllib.parse import urlsplit
            parsed = urlsplit(url_value)
            valid_url = parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password and not parsed.fragment
            _ = parsed.port
        except (ValueError, UnicodeError):
            valid_url = False
        if not valid_url:
            return {"ok": False, "error": "Endpoint ảnh cần URL http:// hoặc https:// hợp lệ."}
    secret_input = str(api_key or "").strip()
    target = _image_api_config_path(config_path)
    with _CONFIG_LOCK:
        if target.exists():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                return {"ok": False, "error": "Không thể đọc cấu hình ảnh hiện có; dữ liệu cũ được giữ nguyên."}
        else:
            loaded = _migrate_legacy_image_api_config(target, config_path) or _default_image_api_configs()
        data = _normalize_image_api_configs(loaded)
        previous_ref = data[mode].get("api_key_ref", "")
        secret_ref = previous_ref
        if secret_input:
            if _SECRET_REF.fullmatch(secret_input):
                secret_ref = secret_input
            else:
                secret_ref = _put_credential_in_os_store(secret_input)
                if not secret_ref:
                    return {"ok": False, "error": "Không thể lưu API key vào kho bảo mật của hệ điều hành; hãy dùng secret_ref hợp lệ."}
        if not secret_ref:
            return {"ok": False, "error": "Nhập API key hoặc secret_ref hợp lệ để lưu."}
        data["active_mode"] = mode
        data[mode] = {
            "provider": provider_value,
            "base_url": url_value,
            "api_key_ref": secret_ref,
            "model": model_value,
            "aspect_ratio": ratio_value,
            "size": str(size or "").strip(),
        }
        try:
            _atomic_write_json(target, data)
        except OSError:
            return {"ok": False, "error": "Không lưu được cấu hình API ảnh."}
    return {"ok": True, "path": str(target), "mode": mode, "provider": provider_value}


def get_active_image_api_config(*, config_path: Path | None = None) -> dict[str, str]:
    """Return the active image API profile with its key resolved only in memory."""
    data = load_image_api_configs(config_path=config_path)
    mode = data["active_mode"]
    profile = data[mode]
    secret_ref = str(profile.get("api_key_ref", ""))
    return {
        "mode": mode,
        "provider": str(profile.get("provider", "")),
        "base_url": str(profile.get("base_url", "")),
        "api_key": resolve_secret_ref(secret_ref) or "",
        "model": str(profile.get("model", "")),
        "aspect_ratio": str(profile.get("aspect_ratio", "16:9")),
    }


def check_image_api_connection(
    mode: str,
    *,
    provider: str,
    base_url: str,
    api_key: str,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Perform a small authenticated GET without logging or persisting the key."""
    import urllib.error
    import urllib.parse
    import urllib.request

    if mode not in _IMAGE_API_MODES:
        return {"ok": False, "error": "Chế độ API ảnh không hợp lệ."}
    key_value = str(api_key or "").strip()
    if _SECRET_REF.fullmatch(key_value):
        key_value = resolve_secret_ref(key_value) or ""
    url_value = str(base_url or "").strip()
    if mode == "official":
        if provider not in _OFFICIAL_IMAGE_PROVIDERS:
            return {"ok": False, "error": "Provider ảnh chính hãng không được hỗ trợ."}
        if provider == "gemini_imagen":
            url_value = _OFFICIAL_IMAGE_PROVIDERS[provider] + "/models"
        elif provider == "fal_ai":
            url_value = "https://rest.alpha.fal.ai/models"
        else:
            url_value = _OFFICIAL_IMAGE_PROVIDERS[provider].rstrip("/") + "/models"
    else:
        if provider not in {"openai_compatible", "custom_endpoint"}:
            return {"ok": False, "error": "Kiểu endpoint ảnh bên thứ 3 không hợp lệ."}
        try:
            parsed = urllib.parse.urlsplit(url_value)
            valid_url = parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password and not parsed.fragment
            _ = parsed.port
        except (ValueError, UnicodeError):
            valid_url = False
        if not valid_url:
            return {"ok": False, "error": "Endpoint ảnh cần URL http:// hoặc https:// hợp lệ."}
        if mode == "third_party" and parsed.path.rstrip("/").endswith("/v1/images/generations"):
            url_value = parsed._replace(path="/v1/models", query="", fragment="").geturl()
        elif provider == "openai_compatible" and not parsed.path.rstrip("/").endswith(("/models", "/images/generations")):
            url_value = url_value.rstrip("/") + "/models"
        elif provider == "custom_endpoint" and not parsed.path.rstrip("/"):
            return {"ok": False, "error": "Endpoint ảnh tùy chỉnh cần đường dẫn API cụ thể."}
    headers = {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    }
    if key_value and provider == "fal_ai":
        headers["Authorization"] = f"Key {key_value}"
    elif key_value and provider == "gemini_imagen":
        headers["x-goog-api-key"] = key_value
    elif key_value and provider == "replicate":
        headers["Authorization"] = f"Bearer {key_value}"
    elif key_value:
        headers["Authorization"] = f"Bearer {key_value}"
    request = urllib.request.Request(url_value, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=max(1.0, min(15.0, float(timeout)))) as response:
            status = int(getattr(response, "status", 200) or 200)
            if 200 <= status < 400:
                return {"ok": True, "status": status}
            return {"ok": False, "error": f"Endpoint ảnh trả về HTTP {status}."}
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "ignore")[:300]
        except (OSError, AttributeError):
            detail = ""
        if key_value and detail:
            detail = detail.replace(key_value, "[REDACTED]")
        detail_suffix = f" Chi tiết: {detail}" if detail else ""
        if mode == "third_party" and exc.code in {405, 501}:
            return {"ok": False, "reachable": True, "error": f"Host phản hồi nhưng không chấp nhận GET; chưa xác thực được API key.{detail_suffix}"}
        return {"ok": False, "error": f"Endpoint ảnh trả về HTTP {exc.code}; chưa xác thực được kết nối.{detail_suffix}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"ok": False, "error": "Không kết nối được endpoint ảnh; kiểm tra URL, mạng và API key."}


def save_api_provider(provider: dict[str, Any], *, config_path: Path | None = None):
    """Atomically save a provider using a safe ref, migrating pasted secrets to OS keychain."""
    if not isinstance(provider, dict):
        return {"ok": False, "error": "Cấu hình provider/API không hợp lệ."}
    auth = provider.get("auth")
    if not isinstance(auth, dict):
        return {"ok": False, "error": "Cấu hình provider/API không hợp lệ."}
    provider_id = provider.get("provider_id")
    vendor = provider.get("vendor")
    base_url = str(provider.get("base_url") or "").strip()
    groups = provider.get("capability_groups")
    models = provider.get("models")
    if not isinstance(provider_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", provider_id):
        return {"ok": False, "error": "Mã provider không hợp lệ."}
    if not isinstance(vendor, str) or not vendor.strip():
        return {"ok": False, "error": "Nhà cung cấp API không hợp lệ."}
    try:
        from urllib.parse import urlsplit
        parsed_url = urlsplit(base_url)
        valid_url = parsed_url.scheme.lower() in {"http", "https"} and bool(parsed_url.hostname) and not parsed_url.username and not parsed_url.password and not parsed_url.fragment
        _ = parsed_url.port
    except (ValueError, UnicodeError):
        valid_url = False
    if not valid_url:
        return {"ok": False, "error": "URL API không hợp lệ; cần URL http:// hoặc https:// có host."}
    if (not isinstance(groups, list) or not groups or any(g not in {"llm", "tts", "image_video", "assistant_chat"} for g in groups)
            or not isinstance(models, list) or not models
            or any(not isinstance(m, dict) or not isinstance(m.get("model_id"), str) or not m["model_id"].strip() for m in models)):
        return {"ok": False, "error": "Cần chọn nhóm chức năng và model hợp lệ."}
    ref = str(auth.get("secret_ref", "")).strip()
    if not _SECRET_REF.fullmatch(ref):
        if not ref:
            return {"ok": False, "error": "Nhập API key hoặc secret_ref hợp lệ để lưu."}
        safe_ref = _put_credential_in_os_store(ref)
        if not safe_ref:
            return {"ok": False, "error": "Không thể lưu API key vào kho bảo mật của hệ điều hành; hãy kiểm tra keychain hoặc dùng secret_ref."}
        ref = safe_ref
    target = config_path or (get_writable_data_dir() / "api_config.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    with _CONFIG_LOCK:
        current: dict[str, Any] = {}
        if target.exists():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    current = loaded
            except (OSError, json.JSONDecodeError):
                return {"ok": False, "error": "Không thể đọc cấu hình API hiện có; dữ liệu cũ được giữ nguyên."}
        providers = current.get("providers", [])
        if not isinstance(providers, list):
            providers = []
        providers = [_strip_ui_fields_from_provider(p)[0] for p in providers if isinstance(p, dict) and p.get("provider_id") != provider_id]
        raw_provider = {**provider, "auth": {**auth, "secret_ref": ref}}
        safe_provider, requested_selected, custom_ids = _strip_ui_fields_from_provider(raw_provider)
        providers.append(safe_provider)
        defaults = default_group_defaults()
        if isinstance(current.get("group_defaults"), dict):
            defaults.update({k: v for k, v in current["group_defaults"].items() if k in defaults})
        group = groups[0]
        active_model_id = str(requested_selected or models[0]["model_id"])
        if active_model_id not in [item["model_id"] for item in models]:
            active_model_id = models[0]["model_id"]
        defaults[group] = {"active_provider_id": provider_id, "active_model_id": active_model_id}
        data = {
            "schema_version": "1.0.0",
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "providers": providers,
            "group_defaults": defaults,
            "checkpoint_policy": current.get("checkpoint_policy") if isinstance(current.get("checkpoint_policy"), dict) else default_checkpoint_policy(),
        }
        try:
            validate_config(data)
        except ConfigValidationError as exc:
            return {"ok": False, "error": f"Cấu hình API không hợp lệ theo contract: {exc}"}
        try:
            _atomic_write_json(target, data)
        except OSError:
            return {"ok": False, "error": "Không lưu được cấu hình API vào thư mục dữ liệu."}
        try:
            _save_provider_ui_meta(
                target,
                provider_id=provider_id,
                selected_model_id=active_model_id,
                vendor=vendor,
                custom_model_ids=custom_ids if custom_ids else None,
            )
        except OSError:
            pass
        return {"ok": True, "path": str(target), "provider_id": provider_id, "configured": True, "secret_ref": ref}
