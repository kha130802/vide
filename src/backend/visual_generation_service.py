"""Provider-neutral scene planning, image generation, and static-video rendering."""
from __future__ import annotations

import base64
import json
import math
from importlib import import_module
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from src.backend import api_config_service, llm_transport
from src.backend.paths import get_save_root, get_writable_data_dir
from .audio_generation_service import _join_endpoint
STYLE_ANCHOR = (
    "Dark horror, misty/rainy night, cinematic lighting, consistent visual language, "
    "35mm film grain, landscape 16:9 composition, no text, no watermark."
)
CAMERA_MOTIONS = frozenset({"zoom_in", "zoom_out", "pan_left", "pan_right"})
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_IMAGE_RETRIES = 3
_IMAGE_TIMEOUT_SECONDS = 90
_MAX_IMAGE_RESPONSE_BYTES = 50 * 1024 * 1024


class _RetryableImageAPIError(RuntimeError):
    """An image API failure that is safe to retry for this request."""


def get_visual_output_paths(project_slug: str) -> dict[str, Path]:
    """Return canonical output locations below ``get_save_root()/project_slug``."""
    slug = str(project_slug or "").strip()
    if not slug or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", slug):
        raise ValueError("Project slug không hợp lệ.")
    project_root = get_save_root() / slug
    visuals_dir = project_root / "visuals"
    return {
        "project_dir": project_root,
        "visuals_dir": visuals_dir,
        "visual_plan_path": visuals_dir / "visual_plan.json",
        "video_dir": project_root / "video",
        "video_path": project_root / "video" / "final_16x9.mp4",
    }


def save_visual_plan(visual_plan: dict[str, Any], output_path: str | Path) -> Path:
    """Atomically persist a visual plan as UTF-8 JSON."""
    target = Path(output_path).expanduser().resolve()
    if not isinstance(visual_plan, dict) or not isinstance(visual_plan.get("scenes"), list):
        raise ValueError("Visual plan không hợp lệ.")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=target.parent,
            prefix=f".{target.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary_name = stream.name
            json.dump(visual_plan, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, target)
        temporary_name = None
    finally:
        if temporary_name:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
    return target


def _load_active_llm_config() -> dict[str, Any]:
    """Resolve the active LLM provider/model and secret without persisting the key."""
    config_path = get_writable_data_dir() / "api_config.json"
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("Không đọc được cấu hình LLM đang active.") from exc
    if not isinstance(config, dict):
        raise RuntimeError("Cấu hình LLM không hợp lệ.")
    defaults = config.get("group_defaults")
    llm_default = defaults.get("llm") if isinstance(defaults, dict) else None
    llm_default = llm_default if isinstance(llm_default, dict) else {}
    provider_id = str(llm_default.get("active_provider_id") or "").strip()
    model_id = str(llm_default.get("active_model_id") or "").strip()
    providers = config.get("providers")
    provider = next((item for item in providers if isinstance(item, dict)
                     and str(item.get("provider_id") or "") == provider_id), None) if isinstance(providers, list) else None
    if not provider_id or not isinstance(provider, dict) or provider.get("enabled") is False:
        raise RuntimeError("Chưa cấu hình provider LLM đang active.")
    if "llm" not in provider.get("capability_groups", ["llm"]):
        raise RuntimeError("Provider đang active không hỗ trợ chức năng LLM.")

    models = provider.get("models") if isinstance(provider.get("models"), list) else []
    model_candidates = [item for item in models if isinstance(item, dict)
                        and item.get("capability_group", "llm") == "llm"]
    if not model_id:
        model_id = next((str(item.get("model_id") or "").strip() for item in model_candidates), "")
    if not model_id or (models and not any(item.get("model_id") == model_id for item in model_candidates)):
        raise RuntimeError("Không tìm thấy model LLM hợp lệ đang active.")

    auth = provider.get("auth") if isinstance(provider.get("auth"), dict) else {}
    secret_ref = str(auth.get("secret_ref") or "").strip()
    token = str(api_config_service.resolve_secret_ref(secret_ref) or "").strip()
    if not token or token.startswith(("env:", "secretstore:")):
        raise RuntimeError("Thiếu thông tin xác thực của LLM đang active.")
    base_url = str(provider.get("base_url") or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise RuntimeError("Base URL của LLM đang active không hợp lệ.")
    vendor = str(provider.get("vendor") or "").strip().lower()
    protocol = api_config_service.get_llm_protocol(provider_id, config_path=config_path)
    if protocol not in api_config_service.LLM_PROTOCOLS:
        protocol = "anthropic_messages" if vendor == "anthropic" or "anthropic.com" in parsed.hostname.lower() else "openai_chat_completions"
    settings = api_config_service.get_llm_settings(provider_id, model_id, config_path=config_path)
    return {
        "provider_id": provider_id,
        "provider": provider,
        "vendor": vendor,
        "model": model_id,
        "base_url": base_url,
        "token": token,
        "protocol": protocol,
        "settings": settings if isinstance(settings, dict) else {},
    }


def _parse_plan_json(text: str) -> dict[str, Any]:
    value = str(text or "").strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?\s*|\s*```$", "", value, flags=re.IGNORECASE).strip()
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        start = value.find("{")
        if start < 0:
            raise RuntimeError("LLM không trả về JSON visual plan hợp lệ.") from None
        try:
            parsed, _ = json.JSONDecoder().raw_decode(value[start:])
        except json.JSONDecodeError:
            raise RuntimeError("LLM không trả về JSON visual plan hợp lệ.") from None
    if not isinstance(parsed, dict):
        raise RuntimeError("Visual plan từ LLM phải là JSON object.")
    return parsed


def _chapter_count(chapters_text: Any) -> int | None:
    if isinstance(chapters_text, (list, tuple)):
        return max(1, len(chapters_text))
    if isinstance(chapters_text, dict):
        chapters = chapters_text.get("chapters")
        if isinstance(chapters, list):
            return max(1, len(chapters))
    return None


def _validate_visual_plan(raw: dict[str, Any], target_scenes: int, chapters_text: Any) -> dict[str, Any]:
    scenes = raw.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != target_scenes:
        raise RuntimeError(f"Visual plan phải có đúng {target_scenes} cảnh.")
    chapter_count = _chapter_count(chapters_text)
    clean_scenes: list[dict[str, Any]] = []
    seen_indices: set[int] = set()
    for scene in scenes:
        if not isinstance(scene, dict):
            raise RuntimeError("Scene trong visual plan không hợp lệ.")
        scene_index = scene.get("scene_index")
        chapter_index = scene.get("chapter_index")
        if isinstance(scene_index, bool) or not isinstance(scene_index, int) or scene_index < 1 or scene_index > target_scenes:
            raise RuntimeError("scene_index trong visual plan không hợp lệ.")
        if scene_index in seen_indices:
            raise RuntimeError("scene_index trong visual plan bị trùng.")
        if isinstance(chapter_index, bool) or not isinstance(chapter_index, int) or chapter_index < 1:
            raise RuntimeError("chapter_index trong visual plan không hợp lệ.")
        if chapter_count is not None and chapter_index > chapter_count:
            raise RuntimeError("chapter_index vượt quá số chương đã cung cấp.")
        label = str(scene.get("label") or "").strip()
        prompt = str(scene.get("visual_prompt") or "").strip()
        motion = str(scene.get("camera_motion") or "").strip()
        ratio = scene.get("weight_ratio")
        if not label or not prompt:
            raise RuntimeError("Mỗi scene cần label và visual_prompt không rỗng.")
        if motion not in CAMERA_MOTIONS:
            raise RuntimeError("camera_motion trong visual plan không được hỗ trợ.")
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not math.isfinite(float(ratio)) or ratio <= 0:
            raise RuntimeError("weight_ratio phải là số dương hữu hạn.")
        seen_indices.add(scene_index)
        clean_scenes.append({
            "scene_index": scene_index,
            "chapter_index": chapter_index,
            "label": label,
            "visual_prompt": prompt,
            "camera_motion": motion,
            "weight_ratio": float(ratio),
        })
    if seen_indices != set(range(1, target_scenes + 1)):
        raise RuntimeError("scene_index phải liên tiếp từ 1 đến target_scenes.")
    total_weight = sum(scene["weight_ratio"] for scene in clean_scenes)
    for scene in clean_scenes:
        scene["weight_ratio"] = scene["weight_ratio"] / total_weight
    clean_scenes.sort(key=lambda item: item["scene_index"])
    return {"style_anchor": STYLE_ANCHOR, "scenes": clean_scenes}


def _llm_headers(active: dict[str, Any], token: str) -> dict[str, str]:
    """Build standard request headers from the saved provider auth contract."""
    provider = active.get("provider")
    provider = provider if isinstance(provider, dict) else {}
    auth = provider.get("auth")
    auth = auth if isinstance(auth, dict) else {}
    scheme = str(auth.get("auth_scheme") or "bearer")
    if active.get("vendor") == "google":
        return {"x-goog-api-key": token, "Content-Type": "application/json"}
    if active.get("protocol") == "anthropic_messages":
        return {"x-api-key": token, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}
    if scheme == "header_api_key":
        header_name = str(auth.get("header_name") or "x-api-key").strip()
        return {header_name: token, "Content-Type": "application/json"}
    if scheme == "query_api_key":
        return {"Content-Type": "application/json"}
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _apply_query_auth(endpoint: str, active: dict[str, Any], token: str) -> str:
    """Attach query-key auth only for providers whose config explicitly requests it."""
    provider = active.get("provider")
    provider = provider if isinstance(provider, dict) else {}
    auth = provider.get("auth")
    auth = auth if isinstance(auth, dict) else {}
    if str(auth.get("auth_scheme") or "") != "query_api_key":
        return endpoint
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(endpoint).query, keep_blank_values=True)
    query.append((str(auth.get("header_name") or "key"), token))
    parts = urllib.parse.urlsplit(endpoint)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), ""))


def build_visual_plan(chapters_text: Any, story_bible: Any, target_scenes: int = 5) -> dict[str, Any]:
    """Ask the active LLM for a story-bible-faithful cinematic scene plan."""
    if isinstance(target_scenes, bool) or not isinstance(target_scenes, int) or not 1 <= target_scenes <= 30:
        raise ValueError("target_scenes phải nằm trong khoảng 1–30.")
    active = _load_active_llm_config()
    prompt = (
        "Hãy phân tích nội dung các chương và story_bible, chọn chính xác "
        f"{target_scenes} cảnh mấu chốt có thể minh họa. Mọi nhân vật, bối cảnh và đạo cụ phải "
        "bám sát story_bible; không tự thêm đạo cụ hoặc chi tiết mâu thuẫn. Cảnh phải khác nhau và "
        "được chọn từ diễn biến truyện, không bịa thêm sự kiện. visual_prompt viết bằng tiếng Anh, "
        "mô tả cụ thể chủ thể, bố cục, ánh sáng và đạo cụ khóa; label ngắn gọn bằng tiếng Việt. "
        "chapter_index đánh số từ 1. weight_ratio là tỷ trọng thời lượng dương tương đối. "
        "Chỉ trả JSON object, không markdown, đúng cấu trúc: "
        '{"scenes":[{"scene_index":1,"chapter_index":1,"label":"...",'
        '"visual_prompt":"...","camera_motion":"zoom_in|zoom_out|pan_left|pan_right",'
        '"weight_ratio":1.0}]}\n\n'
        f"STYLE ANCHOR (giữ thống nhất mọi cảnh): {STYLE_ANCHOR}\n"
        "STORY BIBLE:\n" + json.dumps(story_bible, ensure_ascii=False, default=str) +
        "\n\nCHAPTERS:\n" + json.dumps(chapters_text, ensure_ascii=False, default=str)
    )
    settings = active["settings"]
    try:
        max_tokens = int(settings.get("max_tokens") or 4096)
    except (TypeError, ValueError):
        max_tokens = 4096
    max_tokens = max(1024, min(max_tokens, 16000))
    connect_timeout = settings.get("connect_timeout", 20)
    read_timeout = settings.get("read_timeout") or 300
    token = active["token"]
    vendor = active["vendor"]
    base = active["base_url"]
    model = active["model"]

    if vendor == "google":
        encoded_model = urllib.parse.quote(model, safe=".-_:")
        endpoint = f"{base}/models/{encoded_model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "responseMimeType": "application/json"},
        }
        headers = _llm_headers(active, token)
        endpoint = _apply_query_auth(endpoint, active, token)
        response = llm_transport.request_json(endpoint, payload, headers,
            connect_timeout=connect_timeout, read_timeout=read_timeout, retries=1)
        text = llm_transport._extract_json_text(response, "gemini")
    elif active["protocol"] == "anthropic_messages":
        endpoint = _join_endpoint(base, "/messages")
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "system": "Create a structured visual plan. Return only valid JSON, without markdown.",
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = _llm_headers(active, token)
        endpoint = _apply_query_auth(endpoint, active, token)
        response = llm_transport.request_json(endpoint, payload, headers,
            connect_timeout=connect_timeout, read_timeout=read_timeout, retries=1)
        text = llm_transport._extract_json_text(response, "anthropic_messages")
    else:
        endpoint = _join_endpoint(base, "/chat/completions")
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": "Return only valid JSON for the requested visual plan; no markdown."},
                {"role": "user", "content": prompt},
            ],
        }
        headers = _llm_headers(active, token)
        endpoint = _apply_query_auth(endpoint, active, token)
        response = llm_transport.request_json(endpoint, payload, headers,
            connect_timeout=connect_timeout, read_timeout=read_timeout, retries=1)
        text = llm_transport._extract_json_text(response, active["protocol"])
    return _validate_visual_plan(_parse_plan_json(text), target_scenes, chapters_text)


def _json_api_request(
    url: str,
    *,
    payload: dict[str, Any] | None,
    headers: dict[str, str],
    timeout: float = _IMAGE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request_headers = {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        **headers,
    }
    request = urllib.request.Request(url, data=data, headers=request_headers, method="GET" if payload is None else "POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(_MAX_IMAGE_RESPONSE_BYTES + 1)
        if len(raw) > _MAX_IMAGE_RESPONSE_BYTES:
            raise RuntimeError("Image API trả response vượt giới hạn kích thước.")
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise RuntimeError("Image API trả response JSON không hợp lệ.")
        return parsed
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "ignore")[:300]
        except (OSError, AttributeError):
            detail = ""
        api_key = next((value for name, value in request_headers.items()
                        if name.lower() in {"authorization", "x-goog-api-key", "x-api-key"} and value), "")
        if api_key:
            detail = detail.replace(api_key, "[REDACTED]")
            bearer_value = api_key.removeprefix("Bearer ").removeprefix("Key ")
            if bearer_value:
                detail = detail.replace(bearer_value, "[REDACTED]")
        message = f"Image API từ chối yêu cầu: HTTP {exc.code}"
        if detail:
            message += f" - {detail}"
        if exc.code == 429 or 500 <= exc.code <= 599:
            raise _RetryableImageAPIError(message) from None
        raise RuntimeError(message) from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise _RetryableImageAPIError("Không kết nối được image API.") from exc
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("Image API trả response JSON không hợp lệ.") from None


def _download_image(url: str) -> bytes:
    parsed = urllib.parse.urlsplit(str(url or ""))
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise RuntimeError("Image API trả URL ảnh không hợp lệ.")
    request = urllib.request.Request(url, headers={"Accept": "image/*"}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=_IMAGE_TIMEOUT_SECONDS) as response:
            raw = response.read(_MAX_IMAGE_RESPONSE_BYTES + 1)
        if len(raw) > _MAX_IMAGE_RESPONSE_BYTES:
            raise RuntimeError("Ảnh tải về vượt giới hạn kích thước.")
        return raw
    except urllib.error.HTTPError as exc:
        if exc.code == 429 or 500 <= exc.code <= 599:
            raise _RetryableImageAPIError(f"Không tải được ảnh (HTTP {exc.code}).") from None
        raise RuntimeError(f"Không tải được ảnh (HTTP {exc.code}).") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise _RetryableImageAPIError("Không tải được ảnh từ image API.") from exc


def _openai_image_endpoint(config: dict[str, str]) -> str:
    base = str(config.get("base_url") or "").rstrip("/")
    provider = str(config.get("provider") or "")
    if provider == "custom_endpoint":
        return base
    if base.endswith("/images/generations"):
        return base
    if base.endswith("/v1"):
        return f"{base}/images/generations"
    return f"{base}/v1/images/generations"


def _extract_url_from_output(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith(("https://", "http://")):
        return value
    if isinstance(value, dict):
        for key in ("url", "uri"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.startswith(("https://", "http://")):
                return candidate
    return None


def _image_bytes_from_response(response: dict[str, Any]) -> bytes:
    # Gemini generateContent returns image bytes under candidates[].content.parts[].inlineData.
    gemini_candidates = response.get("candidates")
    if isinstance(gemini_candidates, list):
        for candidate in gemini_candidates:
            content = candidate.get("content") if isinstance(candidate, dict) else None
            parts = content.get("parts") if isinstance(content, dict) else None
            if not isinstance(parts, list):
                continue
            for part in parts:
                inline_data = part.get("inlineData") if isinstance(part, dict) else None
                encoded = inline_data.get("data") if isinstance(inline_data, dict) else None
                if isinstance(encoded, str) and encoded:
                    try:
                        raw = base64.b64decode(encoded, validate=True)
                    except (ValueError, base64.binascii.Error):
                        raise RuntimeError("Gemini Image API trả base64 ảnh không hợp lệ.") from None
                    if raw:
                        return raw
    candidates: list[Any] = []
    data = response.get("data")
    if isinstance(data, list) and data:
        candidates.append(data[0])
    images = response.get("images")
    if isinstance(images, list) and images:
        candidates.append(images[0])
    predictions = response.get("predictions")
    if isinstance(predictions, list) and predictions:
        candidates.append(predictions[0])
    output = response.get("output")
    if isinstance(output, list) and output:
        candidates.append(output[0])
    elif output is not None:
        candidates.append(output)
    for candidate in candidates:
        if isinstance(candidate, str):
            image_url = _extract_url_from_output(candidate)
            if image_url:
                return _download_image(image_url)
            continue
        if not isinstance(candidate, dict):
            continue
        encoded = candidate.get("b64_json") or candidate.get("bytesBase64Encoded")
        if not encoded and isinstance(candidate.get("image"), dict):
            encoded = candidate["image"].get("bytesBase64Encoded") or candidate["image"].get("b64_json")
        if isinstance(encoded, str) and encoded:
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (ValueError, base64.binascii.Error):
                raise RuntimeError("Image API trả base64 ảnh không hợp lệ.") from None
            if raw:
                return raw
        image_url = _extract_url_from_output(candidate)
        if image_url:
            return _download_image(image_url)
    raise RuntimeError("Image API không trả ảnh dạng url hoặc b64_json.")


def _request_with_image_retry(operation: Callable[[], bytes]) -> bytes:
    for attempt in range(_IMAGE_RETRIES):
        try:
            raw = operation()
            if not raw:
                raise RuntimeError("Image API trả ảnh rỗng.")
            if not raw.startswith(PNG_SIGNATURE):
                raise RuntimeError("Image API phải trả ảnh PNG để lưu scene_XX.png.")
            return raw
        except _RetryableImageAPIError:
            if attempt + 1 >= _IMAGE_RETRIES:
                raise RuntimeError("Image API tạm thời lỗi sau nhiều lần thử.") from None
            time.sleep(0.2 * (attempt + 1))
    raise RuntimeError("Không thể sinh ảnh scene.")


def _generate_image_bytes(config: dict[str, str], style_anchor: str, scene: dict[str, Any]) -> bytes:
    token = str(config.get("api_key") or "").strip()
    model = str(config.get("model") or "").strip()
    mode = str(config.get("mode") or "")
    provider = str(config.get("provider") or "")
    base = str(config.get("base_url") or "").rstrip("/")
    if not token or not model or not base:
        raise RuntimeError("Cần cấu hình image API, model và secret để tạo ảnh.")
    prompt = f"{style_anchor}\nScene {scene['scene_index']}: {scene['visual_prompt']}"
    aspect_ratio = str(config.get("aspect_ratio") or "16:9")
    size = str(config.get("size") or "1536x1024")

    if mode == "official" and provider == "gemini_imagen":
        endpoint = f"{base}/models/{urllib.parse.quote(model, safe='.-_:')}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE"], "aspectRatio": aspect_ratio},
        }
        response = _json_api_request(endpoint, payload=payload,
            headers={"x-goog-api-key": token, "Content-Type": "application/json"})
        return _image_bytes_from_response(response)

    if mode == "official" and provider == "fal_ai":
        model_path = "/".join(urllib.parse.quote(part, safe="-_.") for part in model.split("/") if part)
        endpoint = f"{base}/{model_path}"
        payload = {"prompt": prompt, "image_size": "landscape_16_9", "num_images": 1}
        response = _json_api_request(endpoint, payload=payload,
            headers={"Authorization": f"Key {token}", "Content-Type": "application/json"})
        return _image_bytes_from_response(response)

    if mode == "official" and provider == "replicate":
        model_path = "/".join(urllib.parse.quote(part, safe="-_.") for part in model.split("/") if part)
        endpoint = f"{base}/models/{model_path}/predictions"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Prefer": "wait=60"}
        response = _json_api_request(endpoint, payload={"input": {"prompt": prompt, "aspect_ratio": aspect_ratio}}, headers=headers)
        status = str(response.get("status") or "succeeded")
        poll_url = (response.get("urls") or {}).get("get") if isinstance(response.get("urls"), dict) else None
        for _ in range(120):
            if status == "succeeded":
                return _image_bytes_from_response(response)
            if status in {"failed", "canceled"}:
                raise RuntimeError("Replicate không hoàn tất yêu cầu tạo ảnh.")
            if not poll_url:
                raise RuntimeError("Replicate chưa trả ảnh hoặc URL trạng thái.")
            time.sleep(0.5)
            response = _json_api_request(str(poll_url), payload=None, headers={"Authorization": f"Bearer {token}"})
            status = str(response.get("status") or "")
        raise RuntimeError("Hết thời gian chờ Replicate tạo ảnh.")

    endpoint = _openai_image_endpoint(config)
    payload = {
        "model": model,
        "prompt": prompt,
        "size": size,
        "n": 1,
        "response_format": "b64_json",
    }
    response = _json_api_request(endpoint, payload=payload,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    return _image_bytes_from_response(response)


def _write_image_atomic(target: Path, content: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=target.parent, prefix=f".{target.name}.",
                                         suffix=".tmp", delete=False) as stream:
            temporary_name = stream.name
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, target)
        temporary_name = None
    finally:
        if temporary_name:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass


def generate_scene_images(visual_plan: dict[str, Any], output_dir: str | Path) -> list[Path]:
    """Generate missing PNG scene images; existing nonempty images are resumed."""
    if not isinstance(visual_plan, dict) or not isinstance(visual_plan.get("scenes"), list):
        raise ValueError("visual_plan không hợp lệ.")
    scenes = visual_plan["scenes"]
    if not scenes:
        raise ValueError("visual_plan không có scene.")
    output = Path(output_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    config = api_config_service.get_active_image_api_config()
    results: list[Path] = []
    if any(not isinstance(scene, dict) for scene in scenes):
        raise ValueError("Scene trong visual_plan không hợp lệ.")
    for scene in sorted(scenes, key=lambda item: item.get("scene_index", 0)):
        index = scene.get("scene_index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 1:
            raise ValueError("scene_index không hợp lệ.")
        if not str(scene.get("visual_prompt") or "").strip():
            raise ValueError("visual_prompt không được để trống.")
        target = output / f"scene_{index:02d}.png"
        if target.is_file() and target.stat().st_size > 0:
            results.append(target)
            continue
        raw = _request_with_image_retry(lambda s=scene: _generate_image_bytes(
            config, str(visual_plan.get("style_anchor") or STYLE_ANCHOR), s))
        _write_image_atomic(target, raw)
        results.append(target)
    return results


def _probe_audio_duration(audio_path: Path) -> float:
    """Read MP3/audio duration with mutagen when installed, otherwise ffprobe."""
    try:
        mutagen_mp3 = import_module("mutagen.mp3")
        duration = float(mutagen_mp3.MP3(str(audio_path)).info.length)
        if math.isfinite(duration) and duration > 0:
            return duration
    except (ImportError, OSError, ValueError, TypeError, AttributeError):
        pass
    try:
        probe = subprocess.run(
            [shutil.which("ffprobe") or "ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        duration = float((probe.stdout or "").strip())
        if probe.returncode == 0 and math.isfinite(duration) and duration > 0:
            return duration
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        pass
    raise RuntimeError("Không đọc được thời lượng audio; cần mutagen hoặc ffprobe hoạt động.")


def _normalise_weights(scenes: list[dict[str, Any]]) -> list[float]:
    values: list[float] = []
    for scene in scenes:
        value = scene.get("weight_ratio", 1.0)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or value <= 0:
            raise ValueError("weight_ratio phải là số dương hữu hạn.")
        values.append(float(value))
    total = sum(values)
    if not total:
        raise ValueError("Tổng weight_ratio phải lớn hơn 0.")
    return [value / total for value in values]


def _build_ffmpeg_command(
    images: list[Path], audio_path: Path, output_path: Path, *, duration: float,
    weights: list[float], motions: list[str], fps: int, width: int, height: int,
    ffmpeg_path: str = "ffmpeg",
) -> list[str]:
    count = len(images)
    if count == 0 or len(weights) != count or len(motions) != count:
        raise ValueError("Số ảnh, tỷ trọng và hiệu ứng camera phải khớp nhau.")
    if any(motion not in CAMERA_MOTIONS for motion in motions):
        raise ValueError("camera_motion không được hỗ trợ.")
    fade = min(1.5, duration / max(4.0 * count, 1.0)) if count > 1 else 0.0
    overlap_budget = fade * (count - 1)
    input_durations = [duration * weight + overlap_budget * weight for weight in weights]
    command = [ffmpeg_path, "-y"]
    for image in images:
        command.extend(["-framerate", str(fps), "-i", str(image)])
    audio_index = count
    command.extend(["-i", str(audio_path)])

    filters: list[str] = []
    for index, (input_duration, motion) in enumerate(zip(input_durations, motions)):
        frames = max(2, int(math.ceil(input_duration * fps)))
        frame_denominator = max(frames - 1, 1)
        if motion == "zoom_in":
            zoom = f"1+0.03*on/{frame_denominator}"
            x_pos = "iw/2-(iw/zoom/2)"
            y_pos = "ih/2-(ih/zoom/2)"
        elif motion == "zoom_out":
            zoom = f"1.03-0.03*on/{frame_denominator}"
            x_pos = "iw/2-(iw/zoom/2)"
            y_pos = "ih/2-(ih/zoom/2)"
        elif motion == "pan_left":
            zoom = "1.03"
            x_pos = f"(iw-iw/zoom)*(1-on/{frame_denominator})"
            y_pos = "ih/2-(ih/zoom/2)"
        else:
            zoom = "1.03"
            x_pos = f"(iw-iw/zoom)*on/{frame_denominator}"
            y_pos = "ih/2-(ih/zoom/2)"
        filters.append(
            f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},zoompan=z='{zoom}':x='{x_pos}':y='{y_pos}':"
            f"d={frames}:s={width}x{height}:fps={fps},setsar=1,format=yuv420p,"
            f"settb=AVTB,setpts=PTS-STARTPTS[v{index}]"
        )

    if count == 1:
        filters.append("[v0]null[vout]")
    else:
        current_label = "v0"
        output_so_far = input_durations[0]
        for index in range(1, count):
            next_label = "vout" if index == count - 1 else f"vx{index}"
            offset = max(0.0, output_so_far - fade)
            filters.append(
                f"[{current_label}][v{index}]xfade=transition=fade:duration={fade:.6f}:"
                f"offset={offset:.6f}[{next_label}]"
            )
            output_so_far += input_durations[index] - fade
            current_label = next_label
    command.extend([
        "-filter_complex", ";".join(filters), "-map", "[vout]", "-map", f"{audio_index}:a:0",
        "-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "22", "-pix_fmt", "nv12",
        "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.6f}",
        "-shortest", "-movflags", "+faststart", str(output_path),
    ])
    return command


def render_static_video_ffmpeg(
    images_dir: str | Path,
    audio_path: str | Path,
    output_path: str | Path,
    visual_plan_path: str | Path,
    fps: int = 25,
    resolution: str = "1920x1080",
) -> Path:
    """Render weighted Ken Burns scenes with 1.5s crossfades and the supplied audio."""
    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 60:
        raise ValueError("fps phải nằm trong khoảng 1–60.")
    match = re.fullmatch(r"(\d{2,5})x(\d{2,5})", str(resolution).lower())
    if not match:
        raise ValueError("resolution phải có dạng WIDTHxHEIGHT.")
    width, height = int(match.group(1)), int(match.group(2))
    if width % 2 or height % 2:
        raise ValueError("Chiều rộng và chiều cao phải là số chẵn cho yuv420p.")
    if width * 9 != height * 16:
        raise ValueError("Video đầu ra phải giữ tỷ lệ khung hình 16:9.")
    plan_path = Path(visual_plan_path).expanduser().resolve()
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("Không đọc được visual_plan.json.") from exc
    scenes = plan.get("scenes") if isinstance(plan, dict) else None
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("visual_plan cần có ít nhất một scene.")
    scenes = sorted(scenes, key=lambda item: int(item.get("scene_index", 0)))
    image_root = Path(images_dir).expanduser().resolve()
    images: list[Path] = []
    for scene in scenes:
        index = scene.get("scene_index") if isinstance(scene, dict) else None
        if isinstance(index, bool) or not isinstance(index, int) or index < 1:
            raise ValueError("scene_index trong visual plan không hợp lệ.")
        image = image_root / f"scene_{index:02d}.png"
        if not image.is_file() or image.stat().st_size <= 0:
            raise RuntimeError(f"Thiếu ảnh cho scene {index:02d}.")
        images.append(image)
    audio = Path(audio_path).expanduser().resolve()
    if not audio.is_file() or audio.stat().st_size <= 0:
        raise ValueError("Audio đầu vào không tồn tại hoặc rỗng.")
    duration = _probe_audio_duration(audio)
    weights = _normalise_weights(scenes)
    motions = [str(scene.get("camera_motion") or "zoom_in") for scene in scenes]
    target = Path(output_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_target = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.tmp{target.suffix or '.mp4'}")
    command = _build_ffmpeg_command(
        images, audio, temporary_target, duration=duration, weights=weights, motions=motions,
        fps=fps, width=width, height=height, ffmpeg_path=shutil.which("ffmpeg") or "ffmpeg",
    )
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=1800, check=False)
        if result.returncode != 0 or not temporary_target.is_file() or temporary_target.stat().st_size <= 0:
            stderr_tail = (result.stderr or "")[-1000:].strip()
            detail = f" Chi tiết FFmpeg: {stderr_tail}" if stderr_tail else ""
            raise RuntimeError(f"FFmpeg không thể dựng video tĩnh 16:9.{detail}")
        os.replace(temporary_target, target)
    except FileNotFoundError:
        raise RuntimeError("Không tìm thấy ffmpeg; hãy cài FFmpeg và thêm vào PATH.") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("FFmpeg hết thời gian chờ khi dựng video.") from None
    finally:
        try:
            temporary_target.unlink(missing_ok=True)
        except OSError:
            pass
    return target
