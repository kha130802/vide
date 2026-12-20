"""Persistent account index for desktop provider profiles (secret references only)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def _path(path: Path | None = None) -> Path:
    if path is not None:
        return path
    from src.backend.paths import get_writable_data_dir
    return get_writable_data_dir() / "accounts.json"


def account_key(name: str) -> str:
    """Return a stable safe identifier for an account display name."""
    import re
    key = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip(".-_").lower()
    return key or "default"


def _backup_corrupt_file(target: Path) -> None:
    if not target.is_file():
        return
    from datetime import datetime
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup = target.with_name(f"{target.name}.corrupt.{stamp}")
    try:
        target.replace(backup)
    except OSError:
        pass


def load_accounts(*, path: Path | None = None) -> dict[str, Any]:
    target = _path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"accounts": ["Default"], "current": "Default"}
    except OSError:
        return {"accounts": ["Default"], "current": "Default"}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
            raise ValueError("accounts root must be an object with accounts list")
        names = [str(item) for item in data["accounts"] if str(item).strip()]
        current = str(data.get("current", "Default"))
        if current not in names:
            names.insert(0, current)
        return {"accounts": list(dict.fromkeys(names)), "current": current}
    except (json.JSONDecodeError, ValueError, TypeError):
        _backup_corrupt_file(target)
        return {"accounts": ["Default"], "current": "Default"}


def rename_account(old_name: str, new_name: str, *, path: Path | None = None) -> dict[str, Any]:
    """Rename one account in the durable profile index atomically."""
    old_value, new_value = str(old_name).strip(), str(new_name).strip()
    if not old_value or not new_value:
        raise ValueError("Tên account không được để trống")
    state = load_accounts(path=path)
    if old_value not in state["accounts"]:
        raise ValueError("Không tìm thấy account cần đổi tên")
    if new_value != old_value and new_value in state["accounts"]:
        raise ValueError("Tên account đã tồn tại")
    names = [new_value if name == old_value else name for name in state["accounts"]]
    current = new_value if state["current"] == old_value else state["current"]
    return save_accounts(names, current, path=path)


def save_accounts(accounts: list[str], current: str, *, path: Path | None = None) -> dict[str, Any]:
    cleaned = list(dict.fromkeys(name.strip() for name in accounts if name.strip()))
    if current.strip() and current.strip() not in cleaned:
        cleaned.append(current.strip())
    if not cleaned:
        cleaned = ["Default"]
    current = current.strip() if current.strip() in cleaned else cleaned[0]
    target = _path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = {"accounts": cleaned, "current": current}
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
    return data
