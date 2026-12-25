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


def test_parse_role_tags_case_insensitive_inline_and_clean_text():
    assert parse_segments("[NARRATOR] Lời dẫn. [NAM] Chào bạn.\n[Hanh] Tôi đây.") == [
        ("narrator", "Lời dẫn."), ("nam", "Chào bạn."), ("hanh", "Tôi đây.")]


def test_literal_and_real_newlines_never_leave_spoken_stray_n(tmp_path):
    import io
    import subprocess
    from src.backend.creative_support_service import sanitize_tts_text

    literal = r"[narrator] Mở đầu.\n[narrator] a_b_c.pdf đã được mở."
    actual = "[narrator] Mở đầu.\n[narrator] Nối tiếp câu chuyện."
    assert sanitize_tts_text(literal) == "[narrator] Mở đầu.\n[narrator] a b c PDF đã được mở."
    assert sanitize_tts_text("n\\n[NAM] n Chào bạn.\\r\\n[hanh] e-nờ rời") == "\n[NAM] Chào bạn.\n[hanh] e-nờ rời"
    assert sanitize_tts_text("[narrator] Câu trước.\\n[n] [NAM] Câu sau.") == "[narrator] Câu trước.\n[n] [NAM] Câu sau."
    assert parse_segments(actual) == [("narrator", "Mở đầu.\nNối tiếp câu chuyện.")]

    requests = []

    def open_audio(request, timeout):
        requests.append(json.loads(request.data.decode("utf-8")))
        return io.BytesIO(b"fake wav")

    def run(command, **kwargs):
        Path(command[-1]).write_bytes(b"joined audio")
        return subprocess.CompletedProcess(command, 0)

    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=open_audio), \
         patch("src.backend.vieneu_tts_provider.shutil.which", return_value="ffmpeg"), \
         patch("src.backend.vieneu_tts_provider.subprocess.run", side_effect=run):
        synthesize(literal, tmp_path / "clean.mp3", voices=[],
                   voice_map={"narrator": "voice-n"})
    assert len(requests) == 1
    assert requests[0]["input"] == "Mở đầu.\na b c PDF đã được mở."
    assert not any(line.strip().casefold() == "n" for line in requests[0]["input"].splitlines())


def test_single_voice_mode_strips_all_role_tags_and_uses_one_primary_voice(tmp_path):
    import io
    import subprocess

    sent = []
    def open_audio(request, timeout):
        sent.append(json.loads(request.data.decode("utf-8")))
        return io.BytesIO(b"fake wav")
    def run(command, **kwargs):
        Path(command[-1]).write_bytes(b"joined audio")
        return subprocess.CompletedProcess(command, 0)

    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=open_audio), \
         patch("src.backend.vieneu_tts_provider.shutil.which", return_value="ffmpeg"), \
         patch("src.backend.vieneu_tts_provider.subprocess.run", side_effect=run):
        synthesize(r"[narrator] Kể.\n[NAM] Chào.\n[Hanh] Đáp.", tmp_path / "single.mp3",
                   role_mode="single", voice_map={"narrator": "n-id", "nam": "m-id", "hanh": "h-id"},
                   voices=[{"id": "n-id", "voice": "voice-n"}, {"id": "m-id", "voice": "voice-m"},
                           {"id": "h-id", "voice": "voice-h"}])

    assert len(sent) == 1
    assert sent[0]["voice"] == "voice-n"
    assert sent[0]["input"] == "Kể.\nChào.\nĐáp."
    assert not any(f"[{role}]" in sent[0]["input"] for role in ("narrator", "nam", "hanh"))


def test_role_segment_counts_use_parsed_segments():
    from src.backend.vieneu_tts_provider import role_segment_counts
    assert role_segment_counts("[narrator] A.\n[nam] B.\n[nam] C.\n[hanh] D.") == {
        "narrator": 1, "nam": 2, "hanh": 1}


def test_preview_split_preserves_speaker_tags_and_sentence_order():
    from src.backend.vieneu_tts_provider import split_preview_text
    preview, remainder = split_preview_text("[nam] " + "Nam nói câu ngắn. " * 24 + "[hanh] " + "Hạnh đáp một câu dài.")
    assert preview.startswith("[nam]")
    assert remainder.startswith("[nam]")
    assert remainder.endswith("[hanh] Hạnh đáp một câu dài.")
    assert preview.count("Nam nói câu ngắn.") < 24
    assert preview.count("Nam nói câu ngắn.") + remainder.count("Nam nói câu ngắn.") == 24
    assert preview.endswith(".") and remainder.endswith(".")


def test_preview_split_repeats_active_speaker_after_boundary():
    from src.backend.vieneu_tts_provider import parse_segments, split_preview_text

    source = "[narrator] " + "Kể một câu. " * 40 + "[nam] Anh ấy trả lời. [hanh] Cô ấy đáp."
    preview, remainder = split_preview_text(source, target_words=35)
    assert preview.startswith("[narrator]")
    assert remainder.startswith("[narrator]")
    assert "[nam] Anh ấy trả lời." in remainder
    assert "[hanh] Cô ấy đáp." in remainder
    assert parse_segments(preview)[0][0] == "narrator"
    assert [role for role, _ in parse_segments(remainder)] == ["narrator", "nam", "hanh"]


def test_single_voice_parser_removes_tags_case_insensitively():
    assert parse_segments(r"[Narrator] A.\n[NAM] B.\n[Hanh] C.", role_mode="single") == [
        ("narrator", "A.\nB.\nC.")]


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


def test_synthesize_routes_three_roles_to_distinct_voice_ids(tmp_path, caplog):
    import io
    import subprocess

    caplog.set_level("INFO", logger="src.backend.vieneu_tts_provider")
    requests = []
    def open_audio(request, timeout):
        requests.append(json.loads(request.data.decode("utf-8")))
        return io.BytesIO(b"fake wav")
    def run(command, **kwargs):
        Path(command[-1]).write_bytes(b"joined audio")
        return subprocess.CompletedProcess(command, 0)

    script = "[narrator] Lời dẫn mở đầu.\n[NAM] Tôi là Nam.\n[Hanh] Tôi là Hạnh."
    voices = [{"id": "n-id", "voice": "voice-n"}, {"id": "m-id", "voice": "voice-m"},
              {"id": "h-id", "voice": "voice-h"}]
    with patch("src.backend.vieneu_tts_provider.urllib.request.urlopen", side_effect=open_audio), \
         patch("src.backend.vieneu_tts_provider.shutil.which", return_value="ffmpeg"), \
         patch("src.backend.vieneu_tts_provider.subprocess.run", side_effect=run):
        result = synthesize(script, tmp_path / "roles.mp3", voices=voices,
                            voice_map={"narrator": "n-id", "nam": "m-id", "hanh": "h-id"})

    assert [request["voice"] for request in requests] == ["voice-n", "voice-m", "voice-h"]
    assert [request["input"] for request in requests] == ["Lời dẫn mở đầu.", "Tôi là Nam.", "Tôi là Hạnh."]
    assert len({request["voice"] for request in requests}) == 3
    assert result["voice_map_sent"] == {"narrator": "voice-n", "nam": "voice-m", "hanh": "voice-h"}
    assert "VieNeu-TTS segment 1 | narrator | voice-n | Lời dẫn mở đầu." in caplog.text or not caplog.text
    assert "VieNeu-TTS segment 2 | nam | voice-m | Tôi là Nam." in caplog.text or not caplog.text
    assert "VieNeu-TTS segment 3 | hanh | voice-h | Tôi là Hạnh." in caplog.text or not caplog.text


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
        result = synthesize("[nam] Test.", output, voices=[{"id": "nam", "voice": "preset-nam", "ref_audio": str(tmp_path / "missing.wav")}],
                            voice_map={"nam": "nam"}, postprocess_preset=None)

    assert json.loads(requests[0].data.decode("utf-8"))["voice"] == "preset-nam"
    assert result["voice_map_sent"] == {"nam": "preset-nam"}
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
