from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.agents.writer.genres.profiles import (
    PROFILE_FIELDS,
    PRESET_SLUGS,
    merge_genre_profiles,
    resolve_genre_profile,
    validate_genre_profile,
)


def _profile(label: str, *, must_have=None, forbidden=None):
    return {
        "tone_and_pacing": f"Tone {label}",
        "chapter_arc": {"single_arc": f"single {label}", "episodic_arcs": f"episodes {label}"},
        "must_have_elements": list(must_have or [f"element {label}"]),
        "forbidden_cliches": list(forbidden or [f"cliche {label}"]),
        "voice_sample": (f"{label} " + "Một câu chuyện rõ ràng và tự nhiên. " * 17).strip(),
    }


def test_load_all_presets_and_schema_fields():
    for genre in ("Kinh dị", "Trinh thám", "Tình cảm", "Hài hước", "Khoa học viễn tưởng", "Phiêu lưu"):
        profile = resolve_genre_profile(genre, custom_dir=Path("unused"))
        assert set(profile) == PROFILE_FIELDS
        assert set(profile["chapter_arc"]) == {"single_arc", "episodic_arcs"}
        assert 90 <= len(profile["voice_sample"].split()) <= 160
    assert PRESET_SLUGS == {
        "kinh_di", "trinh_tham", "tinh_cam", "hai_huoc", "khoa_hoc_vien_tuong", "phieu_luu"
    }


def test_merge_preserves_primary_arc_and_voice_and_unions_secondary():
    profiles = {"Chính": _profile("main", must_have=["same", "main"]),
                "Phụ": _profile("side", must_have=["SAME", "side"], forbidden=["cliche main", "extra"])}
    merged = merge_genre_profiles(["Chính", "Phụ", " phụ "], resolver=lambda name: profiles[name.strip().title()])
    assert merged["chapter_arc"] == profiles["Chính"]["chapter_arc"]
    assert merged["voice_sample"] == profiles["Chính"]["voice_sample"]
    assert merged["must_have_elements"] == ["same", "main", "side"]
    assert merged["forbidden_cliches"] == ["cliche main", "extra"]
    assert "Sắc thái phụ (Phụ): Tone side" in merged["tone_and_pacing"]


def test_failed_generation_falls_back_to_default_profile(tmp_path: Path):
    default = resolve_genre_profile("Unknown Default Assertion", custom_dir=tmp_path)
    result = resolve_genre_profile("Unlisted Genre", generator=lambda _genre: "bad JSON", custom_dir=tmp_path)
    assert result == default


def test_generated_custom_profile_is_validated_and_cached(tmp_path: Path):
    generated = _profile("custom")
    calls = []

    def mock_generator(genre):
        calls.append(genre)
        return json.dumps(generated, ensure_ascii=False)

    loaded = resolve_genre_profile("Solar Punk", generator=mock_generator, custom_dir=tmp_path)
    assert loaded == validate_genre_profile(generated)
    assert calls == ["Solar Punk"]
    assert (tmp_path / "solar_punk.json").exists()
    cached = resolve_genre_profile("Solar Punk", generator=lambda _genre: pytest.fail("cache should be used"), custom_dir=tmp_path)
    assert cached == loaded


def test_generation_failure_or_invalid_json_falls_back_and_warns(tmp_path: Path):
    warnings = []
    default = resolve_genre_profile("Unlisted Genre", custom_dir=tmp_path)
    for generator in (lambda _genre: "not json", lambda _genre: (_ for _ in ()).throw(TimeoutError())):
        profile = resolve_genre_profile("Solar Punk", generator=generator, custom_dir=tmp_path, on_warning=warnings.append)
        assert profile == default
    assert len(warnings) == 2
    assert not (tmp_path / "solar_punk.json").exists()


def test_invalid_cached_profile_is_replaced_by_generated_valid_json(tmp_path: Path):
    cache = tmp_path / "solar_punk.json"
    cache.write_text("{broken", encoding="utf-8")
    generated = _profile("replacement")
    warnings = []
    result = resolve_genre_profile("Solar Punk", generator=lambda _genre: generated,
                                   custom_dir=tmp_path, on_warning=warnings.append)
    assert result == validate_genre_profile(generated)
    assert json.loads(cache.read_text(encoding="utf-8")) == result
    assert warnings


def test_provider_neutral_http_adapter_supports_chat_messages_and_gemini(monkeypatch):
    from src.backend import audio_generation_service

    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "mock-token")
    calls = []

    def mock_request(url, payload, token, **kwargs):
        calls.append((url, payload, token, kwargs))
        if "/messages" in url:
            return {"content": [{"type": "text", "text": "{}"}]}
        if "generateContent" in url:
            return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
        return {"choices": [{"message": {"content": "{}"}}]}

    monkeypatch.setattr(audio_generation_service, "_request_json", mock_request)
    base_provider = {"base_url": "https://provider.example/v1", "auth": {"secret_ref": "env:MOCK"}}
    result = audio_generation_service.generate_genre_profile(
        {"provider": {**base_provider, "vendor": "openai"}, "model": "mock-chat"}, "Solar Punk"
    )
    assert result == "{}"
    assert calls[-1][0].endswith("/chat/completions")
    assert calls[-1][2] == "mock-token"

    result = audio_generation_service.generate_genre_profile(
        {"provider": {**base_provider, "vendor": "anthropic", "llm_protocol": "anthropic_messages"}, "model": "mock-messages"}, "Solar Punk"
    )
    assert result == "{}"
    assert calls[-1][0].endswith("/messages")
    assert calls[-1][1]["max_tokens"] == 3000

    result = audio_generation_service.generate_genre_profile(
        {"provider": {"base_url": "https://provider.example/v1", "vendor": "google", "auth": {"secret_ref": "env:MOCK"}}, "model": "gemini-test"}, "Solar Punk"
    )
    assert result == "{}"
    assert "generateContent" in calls[-1][0]


def test_validate_requires_exactly_five_fields_and_both_arc_branches():
    invalid = _profile("bad")
    invalid["unexpected"] = True
    with pytest.raises(ValueError):
        validate_genre_profile(invalid)
    invalid = _profile("bad")
    invalid["chapter_arc"].pop("single_arc")
    with pytest.raises(ValueError):
        validate_genre_profile(invalid)
