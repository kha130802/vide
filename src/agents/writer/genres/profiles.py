"""Load, validate, cache, and merge provider-neutral story genre profiles."""
from __future__ import annotations

import json
import logging
import re
import sys
import tempfile
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path
from threading import RLock
from typing import Any

from src.backend.paths import resolve_resource

logger = logging.getLogger(__name__)

PRESET_DIR = Path(__file__).with_name("presets")
DEFAULT_PRESET = "_default"
PRESET_SLUGS = {
    "kinh_di", "trinh_tham", "tinh_cam", "hai_huoc",
    "khoa_hoc_vien_tuong", "phieu_luu",
}
PROFILE_FIELDS = frozenset({
    "tone_and_pacing", "chapter_arc", "must_have_elements",
    "forbidden_cliches", "voice_sample",
})
CHAPTER_ARC_FIELDS = frozenset({"single_arc", "episodic_arcs"})
_CACHE_LOCK = RLock()


class GenreProfileError(ValueError):
    """A genre profile does not match the on-disk profile schema."""


def genre_slug(genre: str) -> str:
    """Return a stable ASCII cache/preset slug for a display genre name."""
    if not isinstance(genre, str) or not genre.strip():
        raise ValueError("genre must be a non-empty string")
    if genre.strip().casefold() == DEFAULT_PRESET:
        raise ValueError("_default is reserved")
    value = unicodedata.normalize("NFKD", genre.strip().casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = value.replace("đ", "d")
    slug = re.sub(r"[^a-z0-9]+", "_", value).strip("_") or "genre"
    if slug == DEFAULT_PRESET:
        raise ValueError("_default is reserved")
    return slug


def validate_genre_profile(value: Any) -> dict[str, Any]:
    """Validate and return a detached profile with exactly the five contract fields."""
    if not isinstance(value, Mapping) or set(value) != PROFILE_FIELDS:
        raise GenreProfileError("genre profile must contain exactly the five required fields")
    tone = value.get("tone_and_pacing")
    voice = value.get("voice_sample")
    if not isinstance(tone, str) or not tone.strip():
        raise GenreProfileError("tone_and_pacing must be non-empty text")
    if not isinstance(voice, str) or not voice.strip():
        raise GenreProfileError("voice_sample must be non-empty text")
    word_count = len(voice.split())
    if not 90 <= word_count <= 160:
        raise GenreProfileError("voice_sample must contain approximately 100–150 whitespace-separated words")
    arc = value.get("chapter_arc")
    if not isinstance(arc, Mapping) or set(arc) != CHAPTER_ARC_FIELDS:
        raise GenreProfileError("chapter_arc must contain single_arc and episodic_arcs")
    if any(not isinstance(arc.get(key), str) or not arc[key].strip() for key in CHAPTER_ARC_FIELDS):
        raise GenreProfileError("both chapter_arc branches must contain non-empty text")
    profile: dict[str, Any] = {
        "tone_and_pacing": tone.strip(),
        "chapter_arc": {key: arc[key].strip() for key in ("single_arc", "episodic_arcs")},
        "must_have_elements": _validate_string_list(value.get("must_have_elements"), "must_have_elements"),
        "forbidden_cliches": _validate_string_list(value.get("forbidden_cliches"), "forbidden_cliches"),
        "voice_sample": voice.strip(),
    }
    return profile


def _validate_string_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise GenreProfileError(f"{field} must be a list of non-empty strings")
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        normalized = item.strip()
        key = normalized.casefold()
        if key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def _load_profile(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as stream:
        return validate_genre_profile(json.load(stream))


def _parse_generated_profile(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return validate_genre_profile(value)
    if not isinstance(value, str):
        raise GenreProfileError("profile generator must return JSON text or a mapping")
    text = value.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        return validate_genre_profile(json.loads(text))
    except (json.JSONDecodeError, TypeError) as exc:
        raise GenreProfileError("generated genre profile is not valid JSON") from exc


def _custom_directory(custom_dir: str | Path | None) -> Path:
    if custom_dir is not None:
        return Path(custom_dir)
    if getattr(sys, "frozen", False):
        from src.backend.paths import get_writable_data_dir
        return get_writable_data_dir() / "genres" / "custom"
    return resolve_resource(Path("src/agents/writer/genres/custom"))


def _warn(message: str, on_warning: Callable[[str], None] | None) -> None:
    logger.warning(message)
    if on_warning is not None:
        on_warning(message)


def resolve_genre_profile(
    genre: str,
    *,
    generator: Callable[[str], Any] | None = None,
    custom_dir: str | Path | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Resolve preset -> cached custom -> generated custom -> safe default.

    The generator receives the display genre name and returns JSON text or a
    mapping. Failures, invalid JSON, schema errors, and cache-write errors use
    the bundled default profile and emit a lightweight warning.
    """
    slug = genre_slug(genre)
    preset_slug = slug if slug in PRESET_SLUGS else None
    if preset_slug:
        preset_path = resolve_resource(Path("src/agents/writer/genres/presets") / f"{preset_slug}.json")
        if preset_path.is_file():
            try:
                return _load_profile(preset_path)
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                _warn(f"Preset thể loại {genre!r} không hợp lệ; dùng hồ sơ mặc định ({type(exc).__name__}).", on_warning)
                default_path = resolve_resource(Path("src/agents/writer/genres/presets") / f"{DEFAULT_PRESET}.json")
                return _load_profile(default_path)

    cache_path = _custom_directory(custom_dir) / f"{slug}.json"
    with _CACHE_LOCK:
        if cache_path.is_file():
            try:
                return _load_profile(cache_path)
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                _warn(f"Cache thể loại {genre!r} không hợp lệ; sẽ tạo lại nếu có thể ({type(exc).__name__}).", on_warning)

        if generator is not None:
            try:
                profile = _parse_generated_profile(generator(genre))
                try:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    _warn(f"Không thể ghi cache thể loại {genre!r}; dùng hồ sơ vừa tạo trong phiên ({type(exc).__name__}).", on_warning)
                    return profile
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=cache_path.parent,
                    prefix=f".{slug}.", suffix=".tmp", delete=False,
                ) as stream:
                    temporary_path = Path(stream.name)
                    json.dump(profile, stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                try:
                    temporary_path.replace(cache_path)
                except OSError as exc:
                    temporary_path.unlink(missing_ok=True)
                    _warn(f"Không thể ghi cache thể loại {genre!r}; dùng hồ sơ vừa tạo trong phiên ({type(exc).__name__}).", on_warning)
                return profile
            except Exception as exc:
                try:
                    if "temporary_path" in locals():
                        temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
                _warn(f"Không nạp được hồ sơ thể loại {genre!r}; dùng hồ sơ mặc định ({type(exc).__name__}).", on_warning)
        else:
            _warn(f"Chưa có hồ sơ thể loại {genre!r}; dùng hồ sơ mặc định.", on_warning)
    default_path = resolve_resource(Path("src/agents/writer/genres/presets") / f"{DEFAULT_PRESET}.json")
    return _load_profile(default_path)


def merge_genre_profiles(genres: list[str], *, resolver: Callable[[str], Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Merge ordered genres: first is primary, remaining genres are secondary."""
    if not isinstance(genres, list) or not genres:
        raise ValueError("genres must contain a primary genre")
    resolve = resolver or resolve_genre_profile
    ordered: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    for name in genres:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("each genre must be a non-empty string")
        key = name.strip().casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append((name.strip(), validate_genre_profile(resolve(name.strip()))))
    primary_name, primary = ordered[0]
    must_have = list(primary["must_have_elements"])
    forbidden = list(primary["forbidden_cliches"])
    tones: list[str] = []
    for name, profile in ordered[1:]:
        tones.append(f"Sắc thái phụ ({name}): {profile['tone_and_pacing']}")
        for item in profile["must_have_elements"]:
            if item.casefold() not in {existing.casefold() for existing in must_have}:
                must_have.append(item)
        for item in profile["forbidden_cliches"]:
            if item.casefold() not in {existing.casefold() for existing in forbidden}:
                forbidden.append(item)
    merged = {
        "tone_and_pacing": primary["tone_and_pacing"] + ("\n" + "\n".join(tones) if tones else ""),
        "chapter_arc": dict(primary["chapter_arc"]),
        "must_have_elements": must_have,
        "forbidden_cliches": forbidden,
        "voice_sample": primary["voice_sample"],
    }
    # Keep the primary name available to call sites without adding contract fields.
    return validate_genre_profile(merged)
