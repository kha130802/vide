import json
from pathlib import Path
from unittest.mock import patch

from src.backend.vieneu_tts_provider import list_voices, parse_segments, synthesize


def test_list_voices_falls_back_to_config(tmp_path):
    path = tmp_path / "voices.json"
    path.write_text(json.dumps({"voices": [{"id": "nam", "voice": "v1", "label": "Nam"}]}), encoding="utf-8")
    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=OSError):
        assert list_voices("http://localhost:8000", path=path)[0]["voice"] == "v1"


def test_parse_labeled_and_default_segments():
    assert parse_segments("Đoạn kể.\n[nam] Xin chào.\n[hanh] Tôi đây.") == [
        ("narrator", "Đoạn kể."), ("nam", "Xin chào."), ("hanh", "Tôi đây.")]


def test_preview_split_preserves_speaker_tags_and_sentence_order():
    from src.backend.vieneu_tts_provider import split_preview_text
    preview, remainder = split_preview_text("[nam] " + "Nam nói câu ngắn. " * 24 + "[hanh] " + "Hạnh đáp một câu dài.")
    assert preview.startswith("[nam]")
    assert remainder.startswith("[hanh]")
    assert preview.count("Nam nói câu ngắn.") == 24
    assert "Nam nói câu ngắn." not in remainder
    assert preview.endswith(".") and remainder.endswith(".")


def test_parse_long_segment_splits():
    parts = parse_segments("[nam] " + "a" * 1300)
    assert all(len(text) <= 1200 for _, text in parts)


def test_synthesize_posts_utf8_voices_and_ref_audio_fallback(tmp_path):
    import io
    import json as json_module
    from unittest.mock import Mock
    bodies = []
    def fake_urlopen(request, timeout):
        bodies.append((request.full_url, json_module.loads(request.data.decode("utf-8")), request.headers))
        return io.BytesIO(b"audio bytes")
    fake = Mock(return_value=0)
    fake.side_effect = lambda *a, **kw: (tmp_path / Path(a[0][-1])).write_bytes(b"mp3") or type("R", (), {"returncode": 0})()
    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=fake_urlopen), \
         patch("src.backend.vieneu_tts_provider.shutil.which", return_value="ffmpeg"), \
         patch("src.backend.vieneu_tts_provider.subprocess.run", side_effect=lambda cmd, **kw: (Path(cmd[-1]).write_bytes(b"out"), type("R", (), {"returncode": 0})())[1]):
        sample = tmp_path / "ref.wav"; sample.write_bytes(b"wav")
        synthesize("[narrator] Xin chào.\n[nam] Có ai ở đó không?", tmp_path / "out.mp3",
                   voice_map={"narrator": "n", "nam": "m"},
                   voices=[{"id": "n", "voice": "vn-narrator", "ref_audio": str(sample)}, {"id": "m", "voice": "vn-nam"}],
                   postprocess_preset="warm_story")
    assert [body["voice"] for _, body, _ in bodies] == ["vn-narrator", "vn-nam"]
    assert bodies[0][1]["input"] == "Xin chào."
    assert "ref_audio" not in bodies[0][1]
    assert "Authorization" not in bodies[0][2]
    assert bodies[0][1]["input"].encode("utf-8").decode("utf-8") == "Xin chào."
    assert bodies[0][1]["response_format"] == "wav"


def test_ffmpeg_reencodes_adds_pause_and_runs_preset(tmp_path):
    from pathlib import Path
    commands = []
    def run(cmd, **kwargs):
        commands.append(cmd)
        Path(cmd[-1]).write_bytes(b"encoded")
        return type("Completed", (), {"returncode": 0})()
    def open_audio(request, timeout):
        import io
        return io.BytesIO(b"fake mp3")
    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=open_audio), \
         patch("src.backend.vieneu_tts_provider.shutil.which", return_value="ffmpeg"), \
         patch("src.backend.vieneu_tts_provider.subprocess.run", side_effect=run):
        synthesize("[nam] one.\n[hanh] two.", tmp_path / "joined.mp3", voices=[],
                   voice_map={"nam": "v1", "hanh": "v2", "narrator": "v0"},
                   postprocess_preset="dark_thriller")
    assert all("copy" not in command for command in commands)
    assert "aevalsrc=0:d=0.3" in commands[0][commands[0].index("-filter_complex") + 1]
    assert len(commands) == 2 and "-af" in commands[1]


def test_synthesize_without_postprocess_replaces_output(tmp_path):
    import io
    import subprocess

    outputs = []

    def open_audio(request, timeout):
        return io.BytesIO(b"fake audio")

    def run(cmd, **kwargs):
        target = Path(cmd[-1])
        target.write_bytes(b"merged audio")
        outputs.append(target)
        return subprocess.CompletedProcess(cmd, 0)

    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=open_audio), \
         patch("src.backend.vieneu_tts_provider.shutil.which", return_value="ffmpeg"), \
         patch("src.backend.vieneu_tts_provider.subprocess.run", side_effect=run):
        for preset in (None, "", "Không hậu kỳ"):
            destination = tmp_path / f"no-postprocess-{len(outputs)}.mp3"
            result = synthesize("[nam] Xin chào.", destination, voices=[],
                                voice_map={"nam": "v1", "narrator": "v0"},
                                postprocess_preset=preset)
            assert result["audio_path"] == str(destination.resolve())
            assert destination.read_bytes() == b"merged audio"

    assert len(outputs) == 3
    assert all(not path.exists() for path in outputs)


def test_synthesize_with_missing_ref_audio_falls_back_and_cleans_chunks(tmp_path, caplog):
    import io
    import subprocess

    requests = []
    created = []

    def open_audio(request, timeout):
        requests.append(request)
        return io.BytesIO(b"fake audio")

    def run(cmd, **kwargs):
        target = Path(cmd[-1])
        target.write_bytes(b"merged audio")
        created.append(target)
        return subprocess.CompletedProcess(cmd, 0)

    output = tmp_path / "fallback.mp3"
    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=open_audio), \
         patch("src.backend.vieneu_tts_provider.shutil.which", return_value="ffmpeg"), \
         patch("src.backend.vieneu_tts_provider.subprocess.run", side_effect=run):
        synthesize("[nam] Test.", output, voices=[{"id": "nam", "voice": "preset-nam", "ref_audio": str(tmp_path / "missing.wav")}],
                   voice_map={"nam": "nam"}, postprocess_preset=None)

    assert json.loads(requests[0].data.decode("utf-8"))["voice"] == "preset-nam"
    assert "Không tìm thấy ref_audio" in caplog.text
    assert output.read_bytes() == b"merged audio"
    assert all(not path.exists() for path in created)
    assert not list(tmp_path.glob(".*.e*.mp3"))


def test_ffmpeg_real_two_chunk_join(tmp_path):
    import shutil
    import subprocess
    from pathlib import Path
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        import pytest
        pytest.skip("ffmpeg is not installed")
    wavs = []
    for i in range(2):
        wav = tmp_path / f"{i}.wav"
        subprocess.run([ffmpeg, "-y", "-f", "lavfi", "-i", f"sine=frequency={440 + i * 100}:duration=0.2", "-ar", "22050", "-ac", "1", str(wav)], capture_output=True, check=True)
        wavs.append(wav.read_bytes())
    import io
    from unittest.mock import patch
    responses = iter(wavs)
    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=lambda *a, **k: io.BytesIO(next(responses))):
        result = synthesize("[nam] A.\n[hanh] B.", tmp_path / "joined.wav", voices=[],
                            voice_map={"nam": "v1", "hanh": "v2", "narrator": "v0"}, response_format="wav")
    assert Path(result["audio_path"]).stat().st_size > 0
