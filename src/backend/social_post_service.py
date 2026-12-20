"""Persistent local social-account and post workflow primitives.

No platform network calls are made by this module. A user's explicit post
confirmation records a locally queued action; integrations can be added later.
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

PLATFORMS = ("YouTube", "TikTok", "Facebook", "Instagram")


def _atomic_json(target: Path, data: Any) -> Path:
    target = Path(target).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent,
                                         prefix=f".{target.name}.", suffix=".tmp", delete=False) as stream:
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
    return target


def _accounts_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    from src.backend.paths import get_writable_data_dir
    return get_writable_data_dir() / "social_accounts.json"


def _backup_corrupt_file(target: Path) -> None:
    if not target.is_file():
        return
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup = target.with_name(f"{target.name}.corrupt.{stamp}")
    try:
        target.replace(backup)
    except OSError:
        pass


def load_social_accounts(path: str | Path | None = None) -> dict[str, Any]:
    target = _accounts_path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"accounts": [], "current": ""}
    except OSError:
        return {"accounts": [], "current": ""}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("social_accounts root must be an object")
        accounts = data.get("accounts", [])
        clean = [dict(a) for a in accounts if isinstance(a, dict) and a.get("id") and a.get("platform") in PLATFORMS]
        current = str(data.get("current", ""))
        if current not in [a["id"] for a in clean]: current = clean[0]["id"] if clean else ""
        return {"accounts": clean, "current": current}
    except (json.JSONDecodeError, ValueError, TypeError):
        _backup_corrupt_file(target)
        return {"accounts": [], "current": ""}


def save_social_account(name: str, platform: str, *, account_id: str = "", secret_ref: str = "", api_endpoint: str = "",
                        path: str | Path | None = None) -> dict[str, Any]:
    from src.backend.api_config_service import _SECRET_REF
    label, selected = str(name).strip(), str(platform).strip()
    if not label or selected not in PLATFORMS:
        raise ValueError("Cần tên tài khoản và nền tảng MXH hợp lệ.")
    ref = str(secret_ref or "").strip()
    if ref and not _SECRET_REF.fullmatch(ref):
        from src.backend.api_config_service import _put_credential_in_os_store
        safe_ref = _put_credential_in_os_store(ref)
        if not safe_ref:
            raise ValueError("Không thể lưu thông tin xác thực an toàn; dùng secret_ref hoặc kiểm tra kho bảo mật hệ điều hành.")
        ref = safe_ref
    state = load_social_accounts(path)
    existing = next((a for a in state["accounts"] if a["id"] == account_id), None)
    identity = str(account_id or (existing or {}).get("id") or f"{selected.lower()}-{uuid.uuid4().hex[:10]}")
    endpoint = str(api_endpoint or (existing or {}).get("api_endpoint", "")).strip()
    if endpoint:
        from urllib.parse import urlsplit
        parsed = urlsplit(endpoint)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("Endpoint tài khoản không hợp lệ.")
    record = {"id": identity, "name": label, "platform": selected, "account_ref": str((existing or {}).get("account_ref", "")),
              "secret_ref": ref or str((existing or {}).get("secret_ref", "")), "api_endpoint": endpoint}
    # If no new auth field is supplied during edit, preserve the current safe reference.
    if account_id:
        state["accounts"] = [record if a["id"] == identity else a for a in state["accounts"]]
        if not any(a["id"] == identity for a in state["accounts"]): state["accounts"].append(record)
    else:
        state["accounts"].append(record)
    state["current"] = identity
    _atomic_json(_accounts_path(path), state)
    return state


def select_social_account(account_id: str, *, path: str | Path | None = None) -> dict[str, Any]:
    state = load_social_accounts(path)
    if account_id not in [a["id"] for a in state["accounts"]]: raise ValueError("Không tìm thấy tài khoản MXH.")
    state["current"] = account_id
    _atomic_json(_accounts_path(path), state)
    return state


def delete_social_account(account_id: str, *, path: str | Path | None = None) -> dict[str, Any]:
    state = load_social_accounts(path)
    state["accounts"] = [a for a in state["accounts"] if a["id"] != account_id]
    state["current"] = state["accounts"][0]["id"] if state["accounts"] else ""
    _atomic_json(_accounts_path(path), state)
    return state


def suggested_title(*sources: str) -> str:
    for source in sources:
        text = " ".join(str(source or "").split())
        if text:
            sentence = text.split(".", 1)[0].strip()
            return (sentence[:77].rstrip() + "…") if len(sentence) > 80 else sentence[:80]
    return "Câu chuyện mới của tôi"


def default_schedule(now: datetime | None = None) -> str:
    value = (now or datetime.now().astimezone()) + timedelta(hours=1)
    return value.replace(second=0, microsecond=0).isoformat(timespec="minutes")


def validate_post(post: dict[str, Any], *, script: str = "", voice_path: str = "", clip_path: str = "", image_path: str = "", account: dict[str, Any] | None = None,
                  now: datetime | None = None) -> dict[str, Any]:
    from pathlib import Path
    issues = []
    story = str(script or post.get("script") or "").strip()
    if not story:
        issues.append("Truyện/kịch bản chưa có nội dung.")
    voice = str(voice_path or post.get("voice_path") or "").strip()
    if not voice:
        issues.append("Chưa chọn tệp voice.")
    else:
        try:
            file = Path(voice).expanduser()
            if not file.is_file() or file.stat().st_size <= 0: issues.append("Tệp voice không tồn tại hoặc có kích thước 0 byte.")
        except (OSError, ValueError):
            issues.append("Không thể kiểm tra tệp voice.")
    if image_path:
        try:
            image = Path(image_path).expanduser()
            if not image.is_file() or image.stat().st_size <= 0: issues.append("Tệp ảnh nguồn không tồn tại hoặc có kích thước 0 byte.")
        except (OSError, ValueError):
            issues.append("Không thể kiểm tra tệp ảnh nguồn.")
    clip = str(clip_path or post.get("clip_path") or "").strip()
    if not clip:
        issues.append("Chưa dựng clip cuối cùng.")
    else:
        try:
            file = Path(clip).expanduser()
            if not file.is_file() or file.stat().st_size <= 0: issues.append("Clip cuối cùng không tồn tại hoặc có kích thước 0 byte.")
        except (OSError, ValueError):
            issues.append("Không thể kiểm tra tệp clip cuối cùng.")
    if not account or account.get("platform") not in PLATFORMS or not account.get("id"):
        issues.append("Chưa chọn tài khoản MXH đích hợp lệ.")
    if not str(post.get("title", "")).strip():
        issues.append("Tiêu đề bài đăng đang để trống.")
    schedule = str(post.get("scheduled_at", "")).strip()
    try:
        when = datetime.fromisoformat(schedule)
        reference = now or datetime.now().astimezone()
        if when.tzinfo is None: when = when.replace(tzinfo=reference.tzinfo)
        if when <= reference: issues.append("Thời gian lên lịch phải ở tương lai.")
    except ValueError:
        issues.append("Thời gian lên lịch không hợp lệ.")
    return {"ok": not issues, "issues": issues, "checked_at": (now or datetime.now().astimezone()).isoformat(timespec="seconds")}


def build_post(platform: str, title: str, content: str, *, script: str = "", voice_path: str = "", clip_path: str = "",
               account_id: str = "", scheduled_at: str = "") -> dict[str, str]:
    selected = str(platform).strip()
    if selected not in PLATFORMS: raise ValueError("Nền tảng MXH không được hỗ trợ.")
    return {"platform": selected, "title": str(title).strip(), "content": str(content).strip(),
            "script": str(script).strip(), "voice_path": str(voice_path).strip(), "clip_path": str(clip_path).strip(), "account_id": str(account_id),
            "scheduled_at": str(scheduled_at or default_schedule()), "status": "Bản nháp"}


def post_preview(post: dict[str, Any]) -> str:
    lines = [f"[{post['platform']}]", post.get("title", ""), post.get("content", "")]
    if post.get("script"): lines.append("Kịch bản đính kèm: Có")
    if post.get("voice_path"): lines.append("Voice đính kèm: Có")
    if post.get("scheduled_at"): lines.append("Lịch dự kiến: " + str(post["scheduled_at"]))
    lines.append(f"Trạng thái: {post.get('status', 'Bản nháp')}")
    return "\n".join(line for line in lines if line)


def save_draft(post: dict[str, Any], path: str | Path) -> Path:
    return _atomic_json(Path(path), post)


def transition_post(post: dict[str, Any], action: str) -> dict[str, Any]:
    statuses = {"prepare": "Đã chuẩn bị · chờ người dùng kiểm tra", "draft": "Đã lưu nháp cục bộ"}
    if action not in statuses: raise ValueError("Thao tác MXH không hợp lệ.")
    return {**post, "status": statuses[action]}
