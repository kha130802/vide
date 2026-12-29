from __future__ import annotations

import base64
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest

from src.backend import visual_generation_service as visual


def _png_bytes() -> bytes:
    """Build a tiny valid RGB PNG using the standard library."""
    width, height = 2, 2
    raw_rows = b"\x00\x20\x30\x40\x20\x30\x40" * height

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw_rows))
        + chunk(b"IEND", b"")
    )


def _scene(index: int, *, motion: str = "zoom_in", weight: float = 1) -> dict[str, Any]:
    return {
        "scene_index": index,
        "chapter_index": 1,
        "label": f"Cảnh {index}",
        "visual_prompt": f"A consistent cinematic scene number {index}",
        "camera_motion": motion,
        "weight_ratio": weight,
    }


def test_build_visual_plan_uses_active_provider_neutral_transport_and_normalizes_weights(monkeypatch) -> None:
    raw_plan = {"scenes": [_scene(1, weight=2), _scene(2, motion="pan_left", weight=1)]}
    monkeypatch.setattr(visual, "_load_active_llm_config", lambda: {
        "vendor": "openai", "protocol": "openai_chat_completions", "base_url": "https://llm.example/v1",
        "token": "llm-test-secret", "model": "model-test", "settings": {"max_tokens": 2048},
    })
    calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def fake_request(url, payload, headers, **kwargs):
        calls.append((url, payload, headers))
        return {"choices": [{"message": {"content": json.dumps(raw_plan)}}]}

    monkeypatch.setattr(visual.llm_transport, "request_json", fake_request)
    result = visual.build_visual_plan(["Chương 1 nội dung"], {"props": ["chiếc chìa khóa"]}, target_scenes=2)

    assert calls[0][0] == "https://llm.example/v1/chat/completions"
    assert calls[0][2]["Authorization"] == "Bearer llm-test-secret"
    assert result["style_anchor"] == visual.STYLE_ANCHOR
    assert [item["weight_ratio"] for item in result["scenes"]] == pytest.approx([2 / 3, 1 / 3])
    assert all("chiếc chìa khóa" in calls[0][1]["messages"][1]["content"] for _ in [0])


def test_build_visual_plan_routes_anthropic_messages_protocol(monkeypatch) -> None:
    raw_plan = {"scenes": [_scene(1)]}
    monkeypatch.setattr(visual, "_load_active_llm_config", lambda: {
        "vendor": "anthropic", "protocol": "anthropic_messages", "base_url": "https://api.example/v1",
        "token": "llm-test-secret", "model": "claude-test", "settings": {},
    })
    calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def fake_request(url, payload, headers, **kwargs):
        calls.append((url, payload, headers))
        return {"content": [{"type": "text", "text": json.dumps(raw_plan)}]}

    monkeypatch.setattr(visual.llm_transport, "request_json", fake_request)
    result = visual.build_visual_plan("Chapter text", {}, target_scenes=1)

    assert result["scenes"][0]["scene_index"] == 1
    assert calls[0][0] == "https://api.example/v1/messages"
    assert calls[0][1]["model"] == "claude-test"
    assert calls[0][2]["x-api-key"] == "llm-test-secret"


def test_build_visual_plan_routes_google_gemini_provider(monkeypatch) -> None:
    raw_plan = {"scenes": [_scene(1)]}
    monkeypatch.setattr(visual, "_load_active_llm_config", lambda: {
        "vendor": "google", "protocol": "openai_chat_completions", "base_url": "https://google.example/v1beta",
        "token": "llm-test-secret", "model": "gemini-test", "settings": {},
    })
    calls: list[str] = []

    def fake_request(url, payload, headers, **kwargs):
        calls.append(url)
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(raw_plan)}]}}]}

    monkeypatch.setattr(visual.llm_transport, "request_json", fake_request)
    assert visual.build_visual_plan("Chapter text", {}, target_scenes=1)["scenes"]
    assert calls == ["https://google.example/v1beta/models/gemini-test:generateContent"]


def test_build_visual_plan_rejects_invalid_count_and_invalid_llm_scene(monkeypatch) -> None:
    with pytest.raises(ValueError):
        visual.build_visual_plan("text", {}, target_scenes=0)
    monkeypatch.setattr(visual, "_load_active_llm_config", lambda: {
        "vendor": "openai", "protocol": "openai_chat_completions", "base_url": "https://llm.example/v1",
        "token": "test", "model": "model-test", "settings": {},
    })
    monkeypatch.setattr(visual.llm_transport, "request_json", lambda *a, **k: {
        "choices": [{"message": {"content": json.dumps({"scenes": [_scene(1, motion="dolly")]})}}]
    })
    with pytest.raises(RuntimeError, match="camera_motion"):
        visual.build_visual_plan("text", {}, target_scenes=1)


def test_openai_image_post_uses_saved_model_key_headers_and_normalized_endpoint(monkeypatch) -> None:
    import urllib.request

    image = _png_bytes()
    captured: dict[str, Any] = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit: int) -> bytes:
            return json.dumps({"data": [{"b64_json": base64.b64encode(image).decode()}]}).encode()

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["headers"] = dict(request.header_items())
        captured["payload"] = json.loads(request.data.decode())
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    config = {
        "mode": "third_party", "provider": "openai_compatible",
        "base_url": "https://1gw.gwai.cloud/v1/images/generations",
        "api_key": "resolved-keychain-secret", "model": "gpt-image-2", "size": "1536x1024",
    }

    raw = visual._generate_image_bytes(config, visual.STYLE_ANCHOR, _scene(1))

    assert raw == image
    assert captured["url"] == "https://1gw.gwai.cloud/v1/images/generations"
    assert captured["method"] == "POST"
    assert captured["payload"]["model"] == "gpt-image-2"
    assert captured["payload"]["response_format"] == "b64_json"
    headers = {key.lower(): value for key, value in captured["headers"].items()}
    assert headers["authorization"] == "Bearer resolved-keychain-secret"
    assert headers["user-agent"] == "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    assert headers["accept"] == "application/json"


def test_image_api_http_error_includes_detail_and_redacts_key(monkeypatch) -> None:
    import io
    import urllib.error

    def reject_post(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {},
                                     io.BytesIO(b"blocked token-secret-here"))

    monkeypatch.setattr(visual.urllib.request, "urlopen", reject_post)
    with pytest.raises(RuntimeError) as raised:
        visual._json_api_request(
            "https://images.example/v1/images/generations", payload={"model": "gpt-image-2"},
            headers={"Authorization": "Bearer token-secret-here", "Content-Type": "application/json"},
        )

    assert "HTTP 403 - blocked [REDACTED]" in str(raised.value)
    assert "token-secret-here" not in str(raised.value)


@pytest.mark.parametrize("response,kind", [
    ({"data": [{"b64_json": base64.b64encode(_png_bytes()).decode()}]}, "b64"),
    ({"data": [{"url": "https://images.example/render.png"}]}, "url"),
])
def test_generate_scene_images_supports_b64_and_url_and_resumes(tmp_path: Path, monkeypatch, response, kind: str) -> None:
    monkeypatch.setattr(visual.api_config_service, "get_active_image_api_config", lambda: {
        "mode": "third_party", "provider": "openai_compatible", "base_url": "https://images.example/v1",
        "api_key": "image-test-secret", "model": "image-model-test", "aspect_ratio": "16:9", "size": "1536x1024",
    })
    monkeypatch.setattr(visual, "_json_api_request", lambda *a, **k: response)
    downloaded: list[str] = []

    def fake_download(url: str) -> bytes:
        downloaded.append(url)
        return _png_bytes()

    monkeypatch.setattr(visual, "_download_image", fake_download)
    plan = {"style_anchor": "consistent style", "scenes": [_scene(1), _scene(2)]}
    output = tmp_path / "visuals"
    existing = output / "scene_01.png"
    output.mkdir()
    existing.write_bytes(_png_bytes())
    generated = visual.generate_scene_images(plan, output)

    assert generated == [existing, output / "scene_02.png"]
    assert generated[1].read_bytes() == _png_bytes()
    if kind == "url":
        assert downloaded == ["https://images.example/render.png"]
    else:
        assert not downloaded
    assert list(output.glob("*.tmp")) == []


def test_generate_scene_images_retries_transient_error_and_writes_atomically(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(visual.api_config_service, "get_active_image_api_config", lambda: {
        "mode": "official", "provider": "openai", "base_url": "https://images.example/v1",
        "api_key": "image-test-secret", "model": "image-model-test", "aspect_ratio": "16:9",
    })
    attempts = 0

    def flaky_request(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise visual._RetryableImageAPIError("retry")
        return {"data": [{"b64_json": base64.b64encode(_png_bytes()).decode()}]}

    sleeps: list[float] = []
    monkeypatch.setattr(visual, "_json_api_request", flaky_request)
    monkeypatch.setattr(visual.time, "sleep", sleeps.append)
    output = tmp_path / "visuals"
    generated = visual.generate_scene_images({"scenes": [_scene(1)]}, output)

    assert attempts == 2
    assert sleeps == [0.2]
    assert generated[0].read_bytes() == _png_bytes()
    assert not list(output.glob(".*.tmp"))


def test_generate_scene_images_fails_after_three_transient_attempts(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(visual.api_config_service, "get_active_image_api_config", lambda: {
        "mode": "third_party", "provider": "openai_compatible", "base_url": "https://images.example/v1",
        "api_key": "image-test-secret", "model": "image-model-test",
    })
    attempts = 0

    def failing_request(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        raise visual._RetryableImageAPIError("retry")

    monkeypatch.setattr(visual, "_json_api_request", failing_request)
    monkeypatch.setattr(visual.time, "sleep", lambda _seconds: None)
    with pytest.raises(RuntimeError, match="nhiều lần thử"):
        visual.generate_scene_images({"scenes": [_scene(1)]}, tmp_path / "visuals")
    assert attempts == 3
    assert not (tmp_path / "visuals" / "scene_01.png").exists()


def test_generate_scene_images_routes_gemini_generate_content_with_header_key(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, Any] | None, dict[str, str]]] = []
    image = _png_bytes()
    response = {"candidates": [{"content": {"parts": [
        {"text": "generated"},
        {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(image).decode()}},
    ]}}]}
    monkeypatch.setattr(visual, "_json_api_request", lambda url, *, payload, headers, timeout=90: (
        calls.append((url, payload, headers)) or response
    ))
    config = {
        "mode": "official", "provider": "gemini_imagen",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_key": "AQ.test-secret", "model": "gemini-3.1-flash-image", "aspect_ratio": "16:9",
    }

    raw = visual._generate_image_bytes(config, visual.STYLE_ANCHOR, _scene(1))

    assert raw == image
    assert calls[0][0] == (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-3.1-flash-image:generateContent"
    )
    assert calls[0][2]["x-goog-api-key"] == "AQ.test-secret"
    assert "?key=" not in calls[0][0]
    assert calls[0][1]["generationConfig"] == {"responseModalities": ["IMAGE"], "aspectRatio": "16:9"}


def test_generate_scene_images_routes_official_fal_provider(monkeypatch, tmp_path: Path) -> None:
    calls: list[tuple[str, dict[str, Any] | None, dict[str, str]]] = []
    monkeypatch.setattr(visual, "_json_api_request", lambda url, *, payload, headers, timeout=90: (
        calls.append((url, payload, headers)) or {"images": [{"b64_json": base64.b64encode(_png_bytes()).decode()}]}
    ))
    config = {"mode": "official", "provider": "fal_ai", "base_url": "https://fal.run",
              "api_key": "secret", "model": "fal-ai/model-test", "aspect_ratio": "16:9"}
    raw = visual._generate_image_bytes(config, visual.STYLE_ANCHOR, _scene(1))
    assert raw == _png_bytes()
    assert calls[0][0] == "https://fal.run/fal-ai/model-test"
    assert calls[0][2]["Authorization"] == "Key secret"


def test_image_url_rejects_invalid_scheme() -> None:
    with pytest.raises(RuntimeError, match="URL ảnh không hợp lệ"):
        visual._download_image("file:///secret.png")


def test_save_visual_plan_is_atomic_json(tmp_path: Path) -> None:
    target = tmp_path / "visuals" / "visual_plan.json"
    plan = {"style_anchor": visual.STYLE_ANCHOR, "scenes": [_scene(1)]}
    assert visual.save_visual_plan(plan, target) == target.resolve()
    assert json.loads(target.read_text(encoding="utf-8")) == plan
    assert not list(target.parent.glob(".*.tmp"))


def test_get_visual_output_paths_uses_save_root_slug(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(visual, "get_save_root", lambda: tmp_path / "save")
    paths = visual.get_visual_output_paths("demo_project")
    assert paths["visual_plan_path"] == tmp_path / "save" / "demo_project" / "visuals" / "visual_plan.json"
    assert paths["video_path"] == tmp_path / "save" / "demo_project" / "video" / "final_16x9.mp4"
    with pytest.raises(ValueError):
        visual.get_visual_output_paths("../outside")


def test_build_ffmpeg_command_contains_weighted_ken_burns_xfade_and_audio_mapping(tmp_path: Path) -> None:
    images = [tmp_path / "scene_01.png", tmp_path / "scene_02.png"]
    command = visual._build_ffmpeg_command(
        images, tmp_path / "audio.mp3", tmp_path / "out.mp4", duration=20,
        weights=[0.25, 0.75], motions=["zoom_in", "pan_right"], fps=25,
        width=1920, height=1080, ffmpeg_path="fake-ffmpeg",
    )
    assert command[0] == "fake-ffmpeg"
    filter_graph = command[command.index("-filter_complex") + 1]
    assert "zoompan" in filter_graph
    assert "0.03" in filter_graph
    assert "xfade=transition=fade:duration=1.500000" in filter_graph
    assert "offset=3.875000" in filter_graph
    assert "-map" in command and "2:a:0" in command
    assert "1920x1080" in filter_graph
    assert "-t" in command and "20.000000" in command
    assert command[-1].endswith("out.mp4")


def test_render_static_video_uses_ffprobe_and_atomic_ffmpeg_target(tmp_path: Path, monkeypatch) -> None:
    images_dir = tmp_path / "visuals"
    images_dir.mkdir()
    (images_dir / "scene_01.png").write_bytes(_png_bytes())
    (images_dir / "scene_02.png").write_bytes(_png_bytes())
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"test mp3 placeholder")
    plan_file = images_dir / "visual_plan.json"
    plan_file.write_text(json.dumps({"scenes": [_scene(1, weight=1), _scene(2, motion="zoom_out", weight=3)]}), encoding="utf-8")
    monkeypatch.setattr(visual, "_probe_audio_duration", lambda _path: 20.0)
    monkeypatch.setattr(visual.shutil, "which", lambda _name: "mock-ffmpeg")
    seen: dict[str, Any] = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        temp_output = Path(command[-1])
        temp_output.write_bytes(b"rendered mp4")
        return type("Result", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    monkeypatch.setattr(visual.subprocess, "run", fake_run)
    output = tmp_path / "video" / "final_16x9.mp4"
    result = visual.render_static_video_ffmpeg(images_dir, audio, output, plan_file)

    assert result == output.resolve()
    assert result.read_bytes() == b"rendered mp4"
    command = seen["command"]
    filter_graph = command[command.index("-filter_complex") + 1]
    assert "xfade" in filter_graph
    assert "20.000000" in command
    assert not list(output.parent.glob(".*.tmp.mp4"))


@pytest.mark.parametrize("resolution,message", [
    ("1920x1081", "số chẵn"),
    ("1280x800", "16:9"),
    ("not-a-size", "resolution"),
])
def test_render_static_video_rejects_bad_resolution_before_ffmpeg(
    tmp_path: Path, resolution: str, message: str,
) -> None:
    plan_file = tmp_path / "visual_plan.json"
    plan_file.write_text(json.dumps({"scenes": [_scene(1)]}), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        visual.render_static_video_ffmpeg(tmp_path, tmp_path / "audio.mp3", tmp_path / "out.mp4", plan_file,
                                          resolution=resolution)
