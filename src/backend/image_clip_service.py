"""Safe persistent image-source and final-clip workflow."""
from __future__ import annotations

import base64
import json
import os
import struct
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

IMAGE_MODES = ("Ảnh tĩnh", "Ảnh GenAI")


def _config_path(path=None) -> Path:
    if path is not None:
        return Path(path)
    from src.backend.paths import get_writable_data_dir
    return get_writable_data_dir() / "image_clip_config.json"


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


def load_image_config(path=None) -> dict[str, Any]:
    target = _config_path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        data: dict[str, Any] = {}
    except OSError:
        data = {}
    else:
        try:
            loaded = json.loads(raw)
            if not isinstance(loaded, dict):
                raise ValueError("image_clip_config root must be an object")
            data = loaded
        except (json.JSONDecodeError, ValueError, TypeError):
            _backup_corrupt_file(target)
            data = {}
    mode = data.get("image_mode") if data.get("image_mode") in IMAGE_MODES else IMAGE_MODES[0]
    return {"image_mode": mode, "static_image_path": str(data.get("static_image_path", "") or ""),
            "generated_image_path": str(data.get("generated_image_path", "") or ""),
            "image_prompt": str(data.get("image_prompt", "") or "")}


def save_image_config(*, image_mode=None, static_image_path=None, generated_image_path=None, image_prompt=None, path=None) -> dict[str, Any]:
    current = load_image_config(path)
    mode = current["image_mode"] if image_mode is None else str(image_mode)
    if mode not in IMAGE_MODES:
        raise ValueError("Chế độ ảnh không hợp lệ.")
    data = {"image_mode": mode,
            "static_image_path": current["static_image_path"] if static_image_path is None else str(static_image_path or ""),
            "generated_image_path": current["generated_image_path"] if generated_image_path is None else str(generated_image_path or ""),
            "image_prompt": current["image_prompt"] if image_prompt is None else str(image_prompt or "")[:4000]}
    _atomic_json(_config_path(path), data)
    return data


def _atomic_json(target: Path, data: Any) -> Path:
    target = Path(target).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, prefix=".image.", suffix=".tmp", delete=False) as stream:
            temp = stream.name
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(temp, target)
    except OSError:
        if temp:
            try: os.unlink(temp)
            except OSError: pass
        raise
    return target


def validate_image(path: str | Path) -> Path:
    try:
        image = Path(path).expanduser().resolve()
        if not image.is_file() or image.stat().st_size <= 0:
            raise ValueError("Tệp ảnh tĩnh không tồn tại hoặc có kích thước 0 byte.")
        return image
    except (OSError, TypeError, RuntimeError):
        raise ValueError("Không thể truy cập tệp ảnh đã chọn.") from None


def make_default_image(output_path: str | Path) -> Path:
    """Create a simple valid 640x360 BMP background using only the standard library."""
    target = Path(output_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    width, height = 640, 360
    row_size = ((width * 3 + 3) // 4) * 4
    pixels = bytearray()
    for y in range(height):
        row = bytearray()
        for x in range(width):
            blend = int(20 * x / width)
            row.extend((150 + blend, 85 + blend, 35 + blend))
        row.extend(b"\0" * (row_size - len(row)))
        pixels.extend(row)
    header = b"BM" + struct.pack("<IHHI", 54 + len(pixels), 0, 0, 54)
    dib = struct.pack("<IIIHHIIIIII", 40, width, height, 1, 24, 0, len(pixels), 2835, 2835, 0, 0)
    target.write_bytes(header + dib + pixels)
    return validate_image(target)


def generate_image_from_story(*, provider: dict[str, Any], model: str, script: str, prompt: str = "", output_path: str | Path) -> Path:
    """Call an OpenAI-compatible image generation endpoint; never expose provider errors or credentials."""
    from src.backend.api_config_service import resolve_secret_ref
    from src.backend.audio_generation_service import _gemini_model_name, _join_endpoint, _safe_api_url
    import urllib.parse

    base = _safe_api_url(str(provider.get("base_url") or ""))
    secret = resolve_secret_ref((provider.get("auth") or {}).get("secret_ref", ""))
    if not base or not model or not secret or str(secret).startswith(("env:", "secretstore:")):
        raise RuntimeError("Ảnh GenAI cần provider, model và thông tin xác thực đã lưu an toàn.")
    story = " ".join(str(script or "").split())[:2500]
    description = " ".join(str(prompt or "").split())[:1000]
    image_prompt = "Create a cinematic, landscape 16:9 illustration for this story. " + description + " Story: " + story
    google_route = str(provider.get("vendor", "")).lower() == "google"
    if google_route:
        model_id = _gemini_model_name(str(model))
        if not model_id or "/" in model_id or ".." in model_id or "\\" in model_id:
            raise RuntimeError("Model tạo ảnh Google không hợp lệ.")
        encoded_model = urllib.parse.quote(model_id, safe=".-_:")
        route_prefix = "/models/" if "/v1beta" in base else "/v1beta/models/"
        url = _join_endpoint(base, f"{route_prefix}{encoded_model}:generateContent")
        payload_data = {"contents": [{"parts": [{"text": image_prompt}]}],
                        "generationConfig": {"responseModalities": ["IMAGE"]}}
        headers = {"x-goog-api-key": str(secret).strip(), "Content-Type": "application/json"}
    else:
        route = "/images/generations" if base.endswith("/v1") else "/v1/images/generations"
        url = _join_endpoint(base, route)
        payload_data = {"model": model, "prompt": image_prompt, "size": "1024x1024", "response_format": "b64_json"}
        headers = {"Authorization": "Bearer " + str(secret).strip(), "Content-Type": "application/json"}
    headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    payload = json.dumps(payload_data).encode("utf-8")
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8"))
        if google_route:
            parts = body["candidates"][0]["content"]["parts"]
            encoded = next(part["inlineData"]["data"] for part in parts if isinstance(part.get("inlineData"), dict))
        else:
            encoded = body["data"][0]["b64_json"]
        raw = base64.b64decode(encoded, validate=True)
        if not raw:
            raise ValueError
        target = Path(output_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return validate_image(target)
    except urllib.error.HTTPError as exc:
        code = exc.code
        if code in (401, 403):
            raise RuntimeError("Ảnh GenAI bị từ chối xác thực (401/403). Kiểm tra API key.") from None
        if code == 404:
            raise RuntimeError("Không tìm thấy model hoặc endpoint tạo ảnh (404).") from None
        if code == 429:
            raise RuntimeError("API tạo ảnh vượt hạn mức hoặc giới hạn tốc độ (429).") from None
        raise RuntimeError(f"Lỗi HTTP khi sinh ảnh GenAI ({code}).") from None
    except TimeoutError:
        raise RuntimeError("Yêu cầu sinh ảnh GenAI hết thời gian chờ (timeout).") from None
    except Exception:
        raise RuntimeError("Không thể sinh ảnh GenAI; kiểm tra quyền model tạo ảnh, endpoint và kết nối. Thông tin xác thực đã được ẩn.") from None


def build_final_clip(*, voice_path: str | Path, image_path: str | Path, output_path: str | Path, ffmpeg_path: str | None = None) -> Path:
    voice = Path(voice_path).expanduser().resolve()
    image = validate_image(image_path)
    if not voice.is_file() or voice.stat().st_size <= 0:
        raise ValueError("Tệp voice không tồn tại hoặc có kích thước 0 byte.")
    executable = ffmpeg_path or "ffmpeg"
    target = Path(output_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [executable, "-y", "-loop", "1", "-i", str(image), "-i", str(voice), "-c:v", "libx264", "-tune", "stillimage", "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p", "-shortest", "-movflags", "+faststart", str(target)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
        if result.returncode != 0 or not target.is_file() or target.stat().st_size <= 0:
            target.unlink(missing_ok=True)
            raise RuntimeError("ffmpeg không thể ghép ảnh và voice thành clip.")
        return target
    except FileNotFoundError:
        raise RuntimeError("Không tìm thấy ffmpeg. Hãy cài ffmpeg hoặc cấu hình đường dẫn ffmpeg.") from None
    except subprocess.TimeoutExpired:
        target.unlink(missing_ok=True)
        raise RuntimeError("Quá thời gian dựng clip; thử lại với tệp voice ngắn hơn.") from None
