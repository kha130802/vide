"""VieNeu-TTS OpenAI-compatible local API adapter."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from src.backend.paths import get_writable_data_dir

DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_MODEL = "vieneu-tts"
DEFAULT_TIMEOUT = 180
_logger = logging.getLogger(__name__)


def voices_path() -> Path:
    return get_writable_data_dir() / "config" / "voices.json"


def _read_config(path: Path | None = None) -> dict:
    path = path or voices_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_config(data: dict, path: Path | None = None) -> None:
    path = path or voices_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def add_voice(voice_id: str, voice: str, label: str, ref_audio: str | None = None, *, path: Path | None = None) -> None:
    if not voice_id.strip() or not voice.strip() or not label.strip():
        raise ValueError("Nhập ID, Voice ID và nhãn hiển thị.")
    config = _read_config(path)
    entries = [v for v in config.get("voices", []) if v.get("id") != voice_id]
    item = {"id": voice_id.strip(), "voice": voice.strip(), "label": label.strip()}
    if ref_audio:
        item["ref_audio"] = ref_audio
    entries.append(item)
    config["voices"] = entries
    _save_config(config, path)


def list_voices(base_url: str = DEFAULT_BASE_URL, *, path: Path | None = None, timeout: float = 10) -> list[dict]:
    endpoint = base_url.rstrip("/") + "/v1/voices"
    try:
        req = urllib.request.Request(endpoint, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        rows = payload.get("data", payload.get("voices", payload)) if isinstance(payload, dict) else payload
        if isinstance(rows, list):
            remote = [{"id": str(v.get("id", v.get("voice", ""))), "voice": str(v.get("voice", v.get("id", ""))), "label": str(v.get("label", v.get("name", v.get("id", ""))))} for v in rows if isinstance(v, dict)]
            if remote:
                return remote
    except (OSError, ValueError, urllib.error.URLError):
        pass
    return list(_read_config(path).get("voices", []))


def split_preview_text(text: str, *, target_words: int = 85) -> tuple[str, str]:
    """Split at sentence boundaries near 28 seconds without losing active speaker tags."""
    from src.backend.creative_support_service import sanitize_tts_text
    clean = sanitize_tts_text(str(text or "")).strip()
    if not clean:
        return "", ""
    raw_pieces = [part.strip() for part in re.split(r"(?<=[.!?。！？])\s+|\n{2,}", clean) if part.strip()]
    sentences: list[tuple[str | None, str]] = []
    current_speaker: str | None = None
    has_speaker_tags = False
    for part in raw_pieces:
        tagged = re.finditer(r"\[([\w.-]+)\]\s*", part)
        matches = list(tagged)
        if matches:
            # A sentence may contain multiple explicit speaker markers on one
            # physical line; split them before carrying active roles forward.
            if part[:matches[0].start()].strip():
                sentences.append((current_speaker, part[:matches[0].start()].strip()))
            for marker_index, marker in enumerate(matches):
                next_start = matches[marker_index + 1].start() if marker_index + 1 < len(matches) else len(part)
                segment = part[marker.end():next_start].strip()
                current_speaker = marker.group(1)
                has_speaker_tags = True
                if segment:
                    sentences.append((current_speaker, segment))
            continue
        if part:
            sentences.append((current_speaker, part))
    if len(sentences) < 2:
        if has_speaker_tags and sentences:
            speaker, content = sentences[0]
            return (f"[{speaker}] {content}" if speaker else content), ""
        return clean, ""

    best_index, best_distance, words = 1, None, 0
    for index, (_speaker, sentence) in enumerate(sentences[:-1], start=1):
        words += len(sentence.split())
        distance = abs(words - target_words)
        if best_distance is None or distance < best_distance:
            best_index, best_distance = index, distance

    def render(parts: list[tuple[str | None, str]]) -> str:
        rendered: list[str] = []
        previous_speaker: str | None = None
        for index, (speaker, sentence) in enumerate(parts):
            # Each returned side is synthesized independently, so explicitly
            # repeat the active role at its start and whenever it changes.
            if has_speaker_tags and (index == 0 or speaker != previous_speaker):
                rendered.append(f"[{speaker or 'narrator'}] {sentence}")
            else:
                rendered.append(sentence)
            previous_speaker = speaker
        return "\n".join(rendered)

    return render(sentences[:best_index]), render(sentences[best_index:])


def parse_segments(text: str, *, role_mode: str = "multi") -> list[tuple[str, str]]:
    """Split tagged scripts by role, or collapse them to one narrator voice."""
    from src.backend.creative_support_service import sanitize_tts_text

    clean_text = sanitize_tts_text(str(text or ""))
    marker = re.compile(r"\[([\w.-]+)\]\s*", re.IGNORECASE)
    if str(role_mode or "multi").casefold() in {"single", "single_voice", "không phân vai"}:
        stripped = marker.sub("", clean_text).strip()
        return [("narrator", stripped)] if stripped else []
    role_aliases = {"narrator": "narrator", "nam": "nam", "hanh": "hanh"}
    speaker = "narrator"
    segments: list[tuple[str, str]] = []
    for line in clean_text.splitlines():
        cursor = 0
        for match in marker.finditer(line):
            prefix = line[cursor:match.start()].strip()
            if prefix:
                segments.append((speaker, prefix))
            role = match.group(1).casefold()
            speaker = role_aliases.get(role, role)
            cursor = match.end()
        trailing = line[cursor:].strip()
        if trailing:
            segments.append((speaker, trailing))
    merged: list[tuple[str, str]] = []
    for role, value in segments:
        if merged and merged[-1][0] == role:
            merged[-1] = (role, merged[-1][1] + "\n" + value)
        else:
            merged.append((role, value))
    result = []
    for who, value in merged:
        while len(value) > 1200:
            cut = max((value.rfind(mark, 0, 1200) for mark in ".!?。！？\n"), default=-1)
            cut = cut + 1 if cut > 0 else 1200
            result.append((who, value[:cut].strip()))
            value = value[cut:].strip()
        if value: result.append((who, value))
    return result


def role_segment_counts(text: str) -> dict[str, int]:
    """Return per-role tag counts using the same case-insensitive parser semantics."""
    counts = {"narrator": 0, "nam": 0, "hanh": 0}
    try:
        text = re.sub(r"(?:\\+r)?\\+n", "\n", str(text or ""), flags=re.IGNORECASE)
    except re.error:
        text = str(text or "")
    marker = re.compile(r"\[([\w.-]+)\]\s*", re.IGNORECASE)
    active = "narrator"
    for line in text.splitlines():
        if not line.strip():
            continue
        matches = list(marker.finditer(line))
        if not matches:
            counts[active if active in counts else "narrator"] += 1
            continue
        for match in matches:
            active = match.group(1).casefold()
            counts[active if active in counts else "narrator"] += 1
    return counts


def check_health(base_url: str = DEFAULT_BASE_URL, timeout: float = 3) -> tuple[bool, str]:
    try:
        urllib.request.urlopen(base_url.rstrip("/") + "/v1/voices", timeout=timeout).close()
        return True, "VieNeu-TTS đang hoạt động."
    except Exception:
        return False, "Không kết nối được VieNeu-TTS. Hãy bật server và kiểm tra API URL."


def synthesize(text: str, output_path: str | Path, *, base_url: str = DEFAULT_BASE_URL, model: str = DEFAULT_MODEL,
               default_voice: str = "", response_format: str = "mp3", timeout: float = DEFAULT_TIMEOUT,
               voice_map: dict | None = None, voices: list[dict] | None = None, pause: float = .3,
               postprocess_preset: str = "", role_mode: str = "multi") -> dict:
    output = Path(output_path).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    voice_map = voice_map or {}
    entries = voices if voices is not None else list_voices(base_url)
    lookup = {str(v.get("id")): str(v.get("voice", v.get("id", ""))) for v in entries}
    files = []
    merged_path = None
    processed = None
    voice_map_sent: dict[str, str] = {}
    segments = parse_segments(text, role_mode=role_mode)
    # VieNeu's OpenAI-compatible endpoint currently accepts WAV/PCM, while the
    # desktop app's default deliverable is MP3. Request WAV chunks and let ffmpeg
    # encode the final output to the requested format.
    api_response_format = "wav" if response_format.lower() not in {"wav", "pcm"} else response_format.lower()
    if not segments:
        raise ValueError("Không có nội dung để tạo voice VieNeu-TTS.")
    try:
        for index, (speaker, chunk) in enumerate(segments):
            selected = voice_map.get(speaker, voice_map.get("narrator", default_voice))
            selected = lookup.get(str(selected), str(selected or default_voice))
            if not selected:
                raise RuntimeError(f"Chưa cấu hình voice cho speaker '{speaker}'.")
            voice_key = voice_map.get(speaker, voice_map.get("narrator", default_voice))
            voice_entry = next((v for v in entries if str(v.get("id")) == str(voice_key) or str(v.get("voice")) == str(selected)), {})
            ref_audio = str(voice_entry.get("ref_audio") or "").strip()
            if ref_audio:
                if Path(ref_audio).expanduser().is_file():
                    _logger.warning("Voice '%s' có ref_audio nhưng endpoint OpenAI-compatible không hỗ trợ gửi audio tham chiếu; dùng preset voice '%s'.", speaker, selected)
                else:
                    _logger.warning("Không tìm thấy ref_audio '%s' cho voice '%s'; dùng preset voice '%s'.", ref_audio, speaker, selected)
            payload = {"model": model, "voice": selected, "input": chunk, "response_format": api_response_format}
            voice_map_sent[speaker] = selected
            _logger.info("VieNeu-TTS segment %d | %s | %s | %s", index + 1, speaker, selected, chunk[:40].replace("\n", " "))
            # ref_audio is not part of the standard OpenAI-compatible speech schema.
            # Keep it in local configuration, but never send an unsupported parameter.
            request = urllib.request.Request(base_url.rstrip("/") + "/v1/audio/speech",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
            with urllib.request.urlopen(request, timeout=timeout) as response: audio = response.read()
            if not audio: raise RuntimeError("VieNeu-TTS trả về audio rỗng.")
            part = output.with_name(f".{output.stem}.{uuid.uuid4().hex}.{index}.{response_format}")
            part.write_bytes(audio); files.append((part, speaker))
        if not files:
            raise RuntimeError("Không có nội dung để tạo voice.")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg: raise RuntimeError("Cần cài ffmpeg để ghép các đoạn VieNeu-TTS.")
        merged_path = output.with_name(f".{output.stem}.{uuid.uuid4().hex}.tmp.{response_format}")
        processed = merged_path
        # Re-encode to a single consistent stream; concat demuxer stream-copy can
        # preserve incompatible segment headers and ignores duration directives.
        inputs = []
        for path, _speaker in files:
            inputs.extend(["-i", str(path)])
        filters = []
        labels = []
        for i in range(len(files)):
            label = f"a{i}"
            filters.append(f"[{i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=mono[{label}]")
            if i < len(files) - 1 and files[i + 1][1] != files[i][1] and pause > 0:
                padded = f"p{i}"
                filters.append(f"aevalsrc=0:d={float(pause)}:s=44100, aformat=sample_fmts=fltp:channel_layouts=mono[s{i}]")
                filters.append(f"[{label}][s{i}]concat=n=2:v=0:a=1[{padded}]")
                label = padded
            labels.append(f"[{label}]")
        graph = ";".join(filters + ["".join(labels) + f"concat=n={len(files)}:v=0:a=1[out]"])
        codec = {"mp3": "libmp3lame", "wav": "pcm_s16le", "opus": "libopus", "flac": "flac", "aac": "aac"}.get(response_format.lower())
        if not codec:
            raise ValueError(f"Định dạng audio không được hỗ trợ: {response_format}")
        proc = subprocess.run([ffmpeg, "-y", *inputs, "-filter_complex", graph, "-map", "[out]", "-c:a", codec, "-f", response_format, str(merged_path)], capture_output=True, timeout=timeout, check=False)
        if proc.returncode or not merged_path.exists() or not merged_path.stat().st_size: raise RuntimeError("ffmpeg không thể ghép các đoạn VieNeu-TTS.")
        # Keep the provider-level public API functional for direct callers. The
        # desktop pipeline passes an empty preset and applies one shared pass later.
        warm_filter = (
            "equalizer=f=180:t=q:w=1:g=4,equalizer=f=3500:t=q:w=1.5:g=-2,"
            "acompressor=threshold=-18dB:ratio=2.5:attack=10:release=120,"
            "loudnorm=I=-16:TP=-1.5:LRA=11"
        )
        dark_filter = (
            "equalizer=f=130:t=q:w=1:g=4.5,treble=g=-5:f=4000,"
            "aecho=0.8:0.7:45:0.12,atempo=0.95,loudnorm=I=-16:TP=-1.5:LRA=11"
        )
        provider_filters = {
            "warm": warm_filter,
            "warm_story": warm_filter,
            "dark": dark_filter,
            "dark_thriller": dark_filter,
        }
        if postprocess_preset in {None, "", "Không hậu kỳ"}:
            postprocess_preset = ""
        if postprocess_preset:
            if postprocess_preset not in provider_filters:
                raise RuntimeError("Preset hậu kỳ FFmpeg không được hỗ trợ.")
            processed = output.with_name(f".{output.stem}.{uuid.uuid4().hex}.post.tmp.{response_format}")
            command = [ffmpeg, "-y", "-i", str(merged_path), "-af", provider_filters[postprocess_preset],
                       "-c:a", codec, "-f", response_format, str(processed)]
            _logger.info("VieNeu audio postprocess start: preset=%s command=%r", postprocess_preset, command)
            proc = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
            _logger.info("VieNeu audio postprocess finished: preset=%s exit_code=%d",
                         postprocess_preset, proc.returncode)
            if proc.returncode or not processed.exists() or not processed.stat().st_size:
                processed.unlink(missing_ok=True)
                raise RuntimeError(f"Không áp dụng được preset hậu kỳ VieNeu-TTS (exit code {proc.returncode}).")
            processed.replace(merged_path)
            processed = merged_path
        processed.replace(output)
        return {"audio_path": str(output), "segments": len(files), "voice_map_sent": voice_map_sent}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Không kết nối được VieNeu-TTS; hãy bật server và kiểm tra URL.") from exc
    finally:
        for path, _ in files:
            try: path.unlink(missing_ok=True)
            except OSError: pass
        if merged_path is not None:
            try: merged_path.unlink(missing_ok=True)
            except OSError: pass
        if processed is not None:
            try: processed.unlink(missing_ok=True)
            except OSError: pass
