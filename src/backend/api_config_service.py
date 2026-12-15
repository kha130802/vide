"""Safe desktop API configuration persistence using secret references only."""
from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.backend.paths import get_writable_data_dir

_SECRET_REF = re.compile(r"(?:env:[A-Z][A-Z0-9_]*|secretstore:[A-Za-z0-9._-]+)\Z")
_OFFICIAL = {
    "Claude": {"vendor": "anthropic", "base_url": "https://api.anthropic.com/v1", "models": ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2")},
    "Gemini": {"vendor": "google", "base_url": "https://generativelanguage.googleapis.com/v1beta", "models": ("gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon", "gemini-3.5-flash-lite")},
    "GPT": {"vendor": "openai", "base_url": "https://api.openai.com/v1", "models": ("gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna")},
}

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


def save_api_selection(provider_id: str, model_id: str, models: list[dict[str, Any]], *, config_path: Path | None = None) -> bool:
    """Persist selected model and the custom catalog without replacing other providers."""
    target = config_path or (get_writable_data_dir() / "api_config.json")
    try:
        current = json.loads(target.read_text(encoding="utf-8"))
        providers = current.get("providers", [])
        provider = next((item for item in providers if item.get("provider_id") == provider_id), None)
        if not provider:
            return False
        valid_models = [dict(item) for item in models if isinstance(item, dict) and str(item.get("model_id", "")).strip()]
        if model_id not in [item["model_id"] for item in valid_models]:
            return False
        provider["models"] = valid_models
        provider["selected_model_id"] = model_id
        group = next(iter(provider.get("capability_groups", [])), "llm")
        defaults = current.setdefault("group_defaults", {})
        defaults[group] = {"active_provider_id": provider_id, "active_model_id": model_id}
        current["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        _atomic_write_json(target, current)
        return True
    except (OSError, ValueError, TypeError):
        return False


def _atomic_write_json(target: Path, data: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False) as stream:
            temp_name = stream.name
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    except OSError:
        if temp_name:
            try: os.unlink(temp_name)
            except OSError: pass
        raise


def save_api_provider(provider: dict[str, Any], *, config_path: Path | None = None):
    """Atomically save a provider using a safe ref, migrating pasted secrets to OS keychain."""
    auth = provider.get("auth")
    if not isinstance(provider, dict) or not isinstance(auth, dict):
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
    provider_id = provider.get("provider_id")
    providers = [p for p in providers if p.get("provider_id") != provider_id]
    safe_provider = {**provider, "auth": {**provider["auth"], "secret_ref": ref}}
    providers.append(safe_provider)
    defaults = current.get("group_defaults") or {group: {"active_provider_id": None, "active_model_id": None} for group in ("llm", "image_video", "tts", "assistant_chat")}
    group = groups[0]
    defaults.setdefault(group, {})
    active_model_id = str(provider.get("selected_model_id") or models[0]["model_id"])
    if active_model_id not in [item["model_id"] for item in models]:
        active_model_id = models[0]["model_id"]
    safe_provider["selected_model_id"] = active_model_id
    defaults[group] = {"active_provider_id": provider_id, "active_model_id": active_model_id}
    data = {
        "schema_version": "1.0.0",
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "providers": providers,
        "group_defaults": defaults,
        "checkpoint_policy": current.get("checkpoint_policy") or {"on_http_429": True, "on_network_error": True, "on_credit_exhausted": True, "open_config_ui": True},
    }
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False) as stream:
            temp_name = stream.name
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    except OSError:
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
        return {"ok": False, "error": "Không lưu được cấu hình API vào thư mục dữ liệu."}
    return {"ok": True, "path": str(target), "provider_id": provider_id, "configured": True, "secret_ref": ref}
