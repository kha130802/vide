from __future__ import annotations

from src.agents.writer.expand import EXPANSION_PROMPT_RULES
from src.agents.writer.pipeline import write_chapters_in_order
from src.backend import audio_generation_service
from src.backend.creative_support_service import (
    BEAT_TARGET_WORD_MAX,
    BEAT_TARGET_WORD_MIN,
    CHAPTER_REVIEW_WARN_WORDS,
    CHAPTER_TARGET_WORD_MAX,
    CHAPTER_TARGET_WORD_MIN,
    CRAFT_RULES,
    GENRE_VOICE_SAMPLE_NOTE,
    PACING_LABELS,
    PACING_MODES,
    PACING_MODES_RULES,
    CONTINUITY_REVIEW_CHECKLIST,
    build_continuity_review_prompt,
    VOICE_SAMPLE_NOTE,
    analyze_consistency_review,
    analyze_outline_pacing,
    analyze_summary,
    build_creative_guidance,
    sanitize_tts_text,
)


def _words(count: int, token: str = "từ") -> str:
    return " ".join(f"{token}{i}" for i in range(count))


def test_single_and_episodic_arcs_and_canon_tracking():
    genre_profile = {
        "chapter_arc": {
            "single_arc": "Dồn vào một vụ chính.",
            "episodic_arcs": "Chia linh hoạt nhiều vụ nối tiếp.",
        },
        "must_have_elements": ["Manh mối cụ thể"],
    }
    short_outline = analyze_outline_pacing(
        "Lan tìm chìa khóa trong kho.", chapter_count=2, genre_profile=genre_profile
    )
    assert short_outline["arc_mode"] == "single_arc"
    assert "single_arc" in short_outline["guidance"]

    long_outline = analyze_outline_pacing(
        "Lan điều tra vụ mất tích mới.",
        chapter_index=5,
        chapter_count=10,
        active_arc="Vụ 2: Tín hiệu tầng hầm",
        resolved_arcs=["Vụ 1: Chiếc hộp gỗ", "vụ 1: chiếc hộp gỗ"],
        genre_profile=genre_profile,
    )
    assert long_outline["arc_mode"] == "episodic_arcs"
    assert "2–4 chương/vụ" in long_outline["guidance"] or "không ép số chương bằng nhau" in long_outline["guidance"]
    assert "đóng vụ ngay" in long_outline["guidance"] or "chốt vụ đúng theo độ dày tình tiết" in long_outline["guidance"]
    assert long_outline["active_arc"] == "Vụ 2: Tín hiệu tầng hầm"
    assert long_outline["resolved_arcs"] == ["Vụ 1: Chiếc hộp gỗ"]
    assert "dữ kiện lịch sử" in long_outline["guidance"]
    assert "không điều tra lại" in long_outline["guidance"]

    summary = analyze_summary(
        "Lan giải mã tín hiệu mới ở tầng hầm.",
        active_arc="Vụ 2: Tín hiệu tầng hầm",
        resolved_arcs=["Vụ 1: Chiếc hộp gỗ", "Vụ 1: Chiếc hộp gỗ"],
    )
    assert summary["canon"]["active_arc"] == "Vụ 2: Tín hiệu tầng hầm"
    assert summary["canon"]["resolved_arcs"] == ["Vụ 1: Chiếc hộp gỗ"]
    assert "active_arc" in summary["guidance"]
    assert "resolved_arcs" in summary["guidance"]


def test_outline_separates_case_progress_from_book_progress_and_opens_arc_slowly():
    outline = analyze_outline_pacing(
        "Lan tìm thấy hồ sơ có số 17.", chapter_index=1, total_chapters=10,
        arc_chapter_index=1, arc_total_chapters=3, arc_mode="episodic_arcs",
        active_arc="Vụ hồ sơ số 17",
    )
    guidance = outline["guidance"]
    assert outline["arc_chapter_index"] == 1 and outline["arc_total_chapters"] == 3
    assert outline["chapter_index"] == 1 and outline["total_chapters"] == 10
    assert "arc_chapter_index/arc_total_chapters = 1/3" in guidance
    assert "chapter_index/total_chapters = 1/10" in guidance
    assert "chỉ mở vụ" in guidance and "1–2 dấu hiệu bất thường" in guidance
    assert "không dồn điều tra, đối chất, cao trào hoặc kết vụ" in guidance
    assert len(outline["beats"]) == 5

    middle = analyze_outline_pacing(
        "Lan đối chiếu hồ sơ.", chapter_index=5, total_chapters=10,
        arc_chapter_index=2, arc_total_chapters=3, arc_mode="episodic_arcs",
    )
    assert "arc_chapter_index/arc_total_chapters = 2/3" in middle["guidance"]
    assert "chapter_index/total_chapters = 5/10" in middle["guidance"]


def test_outline_beats_soft_target_and_review_threshold_below_1400():
    outline = analyze_outline_pacing("Lan nghe tiếng gõ cửa lúc nửa đêm.", chapter_count=8)
    assert 5 <= len(outline["beats"]) <= 6
    assert outline["target_word_range"] == {
        "min": CHAPTER_TARGET_WORD_MIN,
        "max": CHAPTER_TARGET_WORD_MAX,
    } == {"min": 1800, "max": 2400}
    assert outline["beat_word_range"] == {
        "min": BEAT_TARGET_WORD_MIN,
        "max": BEAT_TARGET_WORD_MAX,
    } == {"min": 350, "max": 450}
    assert outline["review_warn_threshold"] == CHAPTER_REVIEW_WARN_WORDS == 1400
    assert "1800–2400" in outline["guidance"]
    assert "cliffhanger" in outline["guidance"]

    # Deep shortfall below ~1400 warns.
    short_review = analyze_consistency_review(_words(900, "chữ"))
    assert "under_target_length" in {note["category"] for note in short_review["notes"]}

    # Between 1400 and 1800 (and 1800+) must NOT force padding warnings.
    # Also verifies full word count is measured without truncating at 4000 chars.
    mid_review = analyze_consistency_review(_words(1450, "tiếngviet"))
    assert mid_review["word_count"] == 1450
    assert "under_target_length" not in {note["category"] for note in mid_review["notes"]}

    full_review = analyze_consistency_review(_words(1900, "tiếngviet"))
    assert full_review["word_count"] == 1900
    assert "under_target_length" not in {note["category"] for note in full_review["notes"]}

    # Missing beats warns when planned < 5 or delivered < expected.
    missing_plan = analyze_consistency_review(_words(1600), planned_beats=[{"index": 1}, {"index": 2}])
    assert "missing_beats" in {note["category"] for note in missing_plan["notes"]}

    missing_delivered = analyze_consistency_review(
        _words(1600), planned_beats=outline["beats"], delivered_beats=3
    )
    assert "missing_beats" in {note["category"] for note in missing_delivered["notes"]}


def test_pacing_modes_beat_labels_and_voice_sample_note():
    assert set(PACING_MODES) == {"opening_investigation", "dialogue_confrontation", "climax_ending"}
    assert "Mở / Điều tra" in PACING_MODES_RULES
    assert "Thoại / Đối đầu" in PACING_MODES_RULES
    assert "Cao trào / Chốt chương" in PACING_MODES_RULES
    assert "chỉ học độ tiết chế, cách chọn từ và góc nhìn" in VOICE_SAMPLE_NOTE
    assert "không sao chép lặp lại cấu trúc câu" in VOICE_SAMPLE_NOTE
    assert "VOICE_SAMPLE" not in VOICE_SAMPLE_NOTE
    assert "chỉ học độ tiết chế, cách chọn từ và góc nhìn" in GENRE_VOICE_SAMPLE_NOTE

    for count in (1, 8):
        outline = analyze_outline_pacing("Lan mở tập hồ sơ số 12.", chapter_count=count)
        labels = [beat["pacing_label"] for beat in outline["beats"]]
        assert all(label in PACING_LABELS for label in labels)
        assert set(labels) == set(PACING_LABELS)
        assert all(beat["pacing_mode"] in PACING_MODES for beat in outline["beats"])
        assert "[nhịp:" in outline["guidance"]


def test_craft_rules_action_repetition_and_physical_contradiction_review():
    assert "rỗng tình tiết" in CRAFT_RULES
    assert "300 từ đầu" in CRAFT_RULES
    assert "đứng lên/ngồi xuống/nhìn cửa/nhìn giấy" in CRAFT_RULES
    assert "lần đầu nhân vật chính/phụ xuất hiện" in CRAFT_RULES
    assert "không tách thành sơ yếu lý lịch" in CRAFT_RULES
    assert "ghi sổ, chụp ảnh, đo thước" in CRAFT_RULES
    assert "cảm giác không gian/cơ thể" in CRAFT_RULES
    assert "không để 2 câu liên tiếp mở đầu bằng ‘Tôi’" in CRAFT_RULES or "ngôi thứ nhất" in CRAFT_RULES
    assert "hạn chế độc thoại tự biện luận" in CRAFT_RULES
    assert "câu cụt cùng nhịp" in CRAFT_RULES
    assert any("góp ý văn phong" in item.casefold() and "WARN" in item for item in CONTINUITY_REVIEW_CHECKLIST)
    assert any("siêu nhiên/bí ẩn" in item and "FAIL" in item for item in CONTINUITY_REVIEW_CHECKLIST)
    review_prompt = build_continuity_review_prompt(
        story_bible={}, completed_beats=[], previous_chapter_hook="hook", draft="draft",
        chapter_index=2, total_chapters=3,
    )
    assert "siêu nhiên/bí ẩn có chủ ý" in review_prompt
    assert "nhắc lại/đối chiếu manh mối" in review_prompt
    assert "Góp ý mềm" in review_prompt and "warnings" in review_prompt

    repeated = (
        "Lan đứng lên bước quanh bàn làm việc rồi hỏi người bảo vệ. "
        "Sau vài giây cô ngồi lại ghi số phòng 402 vào sổ tay. "
        "Vừa dứt lời, Lan đứng lên lần nữa mà chưa có phát hiện mới."
    )
    repeat_review = analyze_consistency_review(repeated)
    assert "action_repetition" in {note["category"] for note in repeat_review["notes"]}

    contradiction = (
        "Cánh cửa đã khóa chặt và tay nắm cửa không xoay. "
        "Lan bước ra ngoài hành lang tối để gọi người."
    )
    contra_review = analyze_consistency_review(contradiction)
    assert "physical_contradiction" in {note["category"] for note in contra_review["notes"]}

    unlocked_ok = (
        "Cánh cửa đã khóa chặt. "
        "Lan rút chìa số 17 tra vào ổ và mở khóa. "
        "Cô bước ra ngoài hành lang tối."
    )
    unlocked_review = analyze_consistency_review(unlocked_ok)
    assert "physical_contradiction" not in {note["category"] for note in unlocked_review["notes"]}

    concessive_ok = (
        "Cửa đã khóa chặt. Dù vậy bóng người vẫn bước qua cửa như ảo ảnh."
    )
    concessive_review = analyze_consistency_review(concessive_ok)
    assert "physical_contradiction" not in {note["category"] for note in concessive_review["notes"]}

    inner_bolt_contradiction = analyze_consistency_review(
        "Lan đóng cửa và gài chốt từ mặt trong. Cô bước ra hành lang gọi người."
    )
    assert "physical_contradiction" in {note["category"] for note in inner_bolt_contradiction["notes"]}

    sealed_door_contradiction = analyze_consistency_review(
        "Băng niêm phong trên cửa vẫn còn nguyên. Cánh cửa mở hé thêm một gang tay."
    )
    assert "physical_contradiction" in {note["category"] for note in sealed_door_contradiction["notes"]}

    sealed_door_explained = analyze_consistency_review(
        "Băng niêm phong trên cửa vẫn còn nguyên. Dù vậy, cánh cửa tự mở hé như một hiện tượng siêu nhiên."
    )
    assert "physical_contradiction" not in {note["category"] for note in sealed_door_explained["notes"]}

    bound_hands = (
        "Hai tay bị trói chặt sau lưng ghế. "
        "Nam nhanh tay rút điện thoại gọi cảnh sát."
    )
    bound_review = analyze_consistency_review(bound_hands)
    assert "physical_contradiction" in {note["category"] for note in bound_review["notes"]}


def test_pipeline_and_audio_prompt_inject_turn2_rules(monkeypatch, tmp_path):
    assert "PACING MODES" in EXPANSION_PROMPT_RULES
    assert "chỉ học độ tiết chế" in EXPANSION_PROMPT_RULES

    project = {"status": "generating", "chapters": [], "checkpoint": {}}
    captured = {}

    def writer(_index, outline, _bible):
        captured["outline"] = outline
        return _words(1550, "câu")

    result = write_chapters_in_order(
        project,
        {"topic": "story", "genres": ["Trinh thám"], "world_laws": [], "characters": [], "plot_summaries": []},
        4,
        lambda idx: {
            "brief": f"Chương {idx} điều tra manh mối mới.",
            "active_arc": "Vụ 2: Phòng lưu trữ",
            "resolved_arcs": ["Vụ 1: Cánh cửa số 9"],
        },
        writer,
        lambda previous, _bible, _attempt: previous,
        outline_enabled=True,
        consistency_enabled=True,
        summary_enabled=True,
    )
    assert len(result) == 4
    rules = captured["outline"]["writer_rules"]
    assert "PACING MODES" in rules
    assert "1800–2400" in rules
    assert "chỉ học độ tiết chế" in rules
    assert "Vụ 2: Phòng lưu trữ" in rules
    assert "Vụ 1: Cánh cửa số 9" in rules
    assert captured["outline"]["creative_support"]["arc_mode"] == "episodic_arcs"
    assert 5 <= len(captured["outline"]["creative_support"]["beats"]) <= 6
    assert "consistency_review" not in project["chapters"][0]
    assert "summary" not in project["chapters"][0]

    # Audio script prompt carries pacing modes, soft length target, and arc guidance.
    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "mock-token")
    sent_prompts = []

    def fake_request(_url, payload, _token, **_kwargs):
        sent_prompts.append(payload["messages"][1]["content"])
        return {"choices": [{"message": {"content": _words(1501, "word")}}]}

    monkeypatch.setattr(audio_generation_service, "_request_json", fake_request)
    guidance = build_creative_guidance(
        "Điều tra tiếng gọi từ tầng hầm.",
        chapter_count=6,
        active_arc="Vụ 2: Tầng hầm",
        resolved_arcs=["Vụ 1: Mái tôn"],
        consistency_enabled=False,
        summary_enabled=False,
    )["guidance"]
    audio_generation_service.generate_audio_preview(
        {"provider": {"vendor": "openai", "base_url": "https://api.example/v1", "auth": {"secret_ref": "env:MOCK"}}, "model": "mock"},
        {
            "_step": "script",
            "chapter_index": 1,
            "total_chapters": 1,
            "ending": "Open Ending",
            "creative_guidance": guidance,
            "active_arc": "Vụ 2: Tầng hầm",
            "resolved_arcs": ["Vụ 1: Mái tôn"],
            "genre_profile": {
                "tone_and_pacing": "Rõ nhịp",
                "voice_sample": "Mẫu giọng ngắn.",
                "forbidden_cliches": ["Không giải thích dài"],
            },
        },
        tts_config={"mode": "gtts"},
        output_dir=tmp_path,
    )
    prompt = sent_prompts[0]
    assert "PACING MODES" in prompt
    assert "1800–2400" in prompt
    assert "chỉ học độ tiết chế" in prompt
    assert "VOICE_SAMPLE" not in prompt
    assert "active_arc" in prompt and "Vụ 2: Tầng hầm" in prompt
    assert "resolved_arcs" in prompt and "Vụ 1: Mái tôn" in prompt
    assert "episodic_arcs" in prompt


def test_three_chapter_prompt_assigns_distinct_roles_to_chapters_one_and_two(monkeypatch, tmp_path):
    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "mock-token")
    prompts = []

    def fake_request(_url, payload, _token, **_kwargs):
        prompt = payload["messages"][1]["content"]
        prompts.append(prompt)
        content = '{"verdict":"PASS","failures":[],"rewrite_instruction":""}' if prompt.startswith("SUB-AGENT") else _words(1501, "role")
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr(audio_generation_service, "_request_json", fake_request)
    for chapter_index in (1, 2):
        audio_generation_service.generate_audio_preview(
            {"provider": {"vendor": "openai", "base_url": "https://api.example/v1",
                          "auth": {"secret_ref": "env:MOCK"}}, "model": "mock"},
            {"_step": "script", "chapter_index": chapter_index, "total_chapters": 3,
             "ending": "Bad Ending", "story_bible": {"locked_from_chapter_1": {"chapter_index": 1, "script_text": "Ch1"}},
             "completed_beats": [{"chapter_index": 1, "beats": ["Mở đầu"]}],
             "previous_chapter_hook": "Hook trước đó."},
            tts_config={"mode": "gtts"},
        )
    assert "CHƯƠNG 1: khởi đầu và thông báo" in prompts[0]
    chapter_two_prompt = next(prompt for prompt in prompts if "Viết hoàn chỉnh CHƯƠNG 2" in prompt)
    assert "CHƯƠNG 2: bước ngoặt và rời đi" in chapter_two_prompt
    assert "RÀNG BUỘC NỐI CHƯƠNG" in chapter_two_prompt
    assert "không viết tiêu đề chương" in chapter_two_prompt
    assert "không tóm tắt hoặc lặp lại bất kỳ câu nào" in chapter_two_prompt


def test_clean_chapter_transition_removes_heading_and_repeated_opening():
    cleaned = audio_generation_service.clean_chapter_transition(
        'Cô nói: “Đợi tôi ở sân ga.” Đồng hồ chỉ 9 giờ.',
        '## CHƯƠNG 2: Tiếp tục\nCô nói: "Đợi tôi ở sân ga!" Đồng hồ chỉ 9 giờ. Nam quay người bước đi.',
    )
    assert cleaned == "Nam quay người bước đi."


def test_continuity_fail_rewrites_once_with_verbatim_failures_then_passes(monkeypatch, tmp_path):
    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "mock-token")
    prompts = []
    review_count = 0

    def fake_request(_url, payload, _token, **_kwargs):
        nonlocal review_count
        prompt = payload["messages"][1]["content"]
        prompts.append(prompt)
        if prompt.startswith("SUB-AGENT RÀ SOÁT NỐI CHƯƠNG"):
            review_count += 1
            if review_count < 2:
                return {"choices": [{"message": {"content": (
                    '{"verdict":"FAIL","failures":["Lỗi nguyên văn: cảnh cũ bị kể lại"],'
                    '"rewrite_instruction":"Bắt đầu ngay sau hook Chương 1."}'
                )}}]}
            return {"choices": [{"message": {"content": '{"verdict":"PASS","failures":[],"rewrite_instruction":""}'}}]}
        return {"choices": [{"message": {"content": _words(1501, "draft")}}]}

    monkeypatch.setattr(audio_generation_service, "_request_json", fake_request)
    result = audio_generation_service.generate_audio_preview(
        {"provider": {"vendor": "openai", "base_url": "https://api.example/v1",
                       "auth": {"secret_ref": "env:MOCK"}}, "model": "mock"},
        {"_step": "script", "chapter_index": 2, "total_chapters": 3,
         "story_bible": {"locked_from_chapter_1": {"chapter_index": 1}},
         "completed_beats": [{"chapter_index": 1, "beats": ["Đã kết thúc"]}],
         "previous_chapter_hook": "Hook Chương 1."},
        tts_config={"mode": "gtts"}, output_dir=tmp_path,
    )

    rewrites = [prompt for prompt in prompts if prompt.startswith("SUB-AGENT RÀ SOÁT KẾT LUẬN FAIL")]
    assert len(rewrites) == 1
    assert all("Lỗi nguyên văn: cảnh cũ bị kể lại" in prompt for prompt in rewrites)
    assert all("Bắt đầu ngay sau hook Chương 1." in prompt for prompt in rewrites)
    assert result["ok"] is True


def test_continuity_failure_keeps_reason_and_rejected_draft(monkeypatch, tmp_path):
    import pytest

    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "mock-token")
    monkeypatch.setattr(audio_generation_service, "get_writable_data_dir", lambda: tmp_path)
    review_count = 0

    def fake_request(_url, payload, _token, **_kwargs):
        nonlocal review_count
        prompt = payload["messages"][1]["content"]
        if prompt.startswith("SUB-AGENT RÀ SOÁT NỐI CHƯƠNG"):
            review_count += 1
            return {"choices": [{"message": {"content": (
                '{"verdict":"FAIL","failures":["Lý do FAIL dễ hiểu"],'
                '"rewrite_instruction":"Không mở lại cảnh đã khép."}'
            )}}]}
        return {"choices": [{"message": {"content": _words(1501, "draft")}}]}

    monkeypatch.setattr(audio_generation_service, "_request_json", fake_request)
    with pytest.raises(RuntimeError, match="Lý do FAIL dễ hiểu") as error:
        audio_generation_service.generate_audio_preview(
            {"provider": {"vendor": "openai", "base_url": "https://api.example/v1",
                           "auth": {"secret_ref": "env:MOCK"}}, "model": "mock"},
            {"_step": "script", "chapter_index": 2, "total_chapters": 3,
             "story_bible": {"locked_from_chapter_1": {"chapter_index": 1}},
             "completed_beats": [{"chapter_index": 1, "beats": ["Đã kết thúc"]}],
             "previous_chapter_hook": "Hook Chương 1."},
            tts_config={"mode": "gtts"}, output_dir=tmp_path,
        )
    assert review_count == 2
    assert "Không mở lại cảnh đã khép." in str(error.value)
    rejected = list((tmp_path / "debug" / "rejected_chapters").glob("rejected_chapter_2_*.txt"))
    assert len(rejected) == 1
    assert len(rejected[0].read_text(encoding="utf-8").split()) >= 1501


def test_good_ending_final_chapter_prompt_forbids_new_twists_and_cliffhangers(monkeypatch, tmp_path):
    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "mock-token")
    prompts = []

    def fake_request(_url, payload, _token, **_kwargs):
        prompts.append(payload["messages"][1]["content"])
        response = _words(1501, "good") if len(prompts) == 1 else '{"verdict":"PASS","failures":[],"rewrite_instruction":""}'
        return {"choices": [{"message": {"content": response}}]}

    monkeypatch.setattr(audio_generation_service, "_request_json", fake_request)
    audio_generation_service.generate_audio_preview(
        {"provider": {"vendor": "openai", "base_url": "https://api.example/v1",
                       "auth": {"secret_ref": "env:MOCK"}}, "model": "mock"},
        {"_step": "script", "ending": "Good Ending", "chapter_index": 8,
         "total_chapters": 8, "outline_pacing": {"cliffhanger": "end on a new mystery"},
         "story_bible": {"locked_from_chapter_1": {"chapter_index": 1, "script_text": "Canon."}},
         "completed_beats": [{"chapter_index": index, "completed_chapter_text": "Canon."} for index in range(1, 8)],
         "previous_chapter_hook": "The previous chapter ended here."},
        tts_config={"mode": "gtts"}, output_dir=tmp_path)
    prompt = prompts[0]
    assert "KẾT THÚC GOOD ENDING — ĐÂY LÀ CHƯƠNG CUỐI" in prompt
    assert "giải quyết dứt điểm xung đột chính" in prompt
    assert "Tuyệt đối không thêm twist" in prompt
    assert "quy tắc Good Ending ở chương cuối này ưu tiên cao hơn" in prompt


def test_asterisk_characters_are_forbidden_flagged_and_stripped(monkeypatch, tmp_path):
    assert "dấu sao (*)" in CRAFT_RULES
    assert sanitize_tts_text("Lan *nhìn* **cánh cửa**.\n* Mảnh giấy số 17 ***") == "Lan nhìn cánh cửa.\nMảnh giấy số 17"
    assert sanitize_tts_text("Văn bản sạch không đổi.") == "Văn bản sạch không đổi."

    review = analyze_consistency_review("Lan *đứng yên* bên cửa.")
    assert any(note["category"] == "tts_readability" and "(*)" in note["message"] for note in review["notes"])

    # Writer pipeline strips asterisks from both writer and expander outputs.
    project = {"status": "generating", "chapters": [], "checkpoint": {}}
    result = write_chapters_in_order(
        project,
        {"topic": "story", "genres": [], "world_laws": [], "characters": [], "plot_summaries": []},
        1,
        lambda _idx: {"brief": "Lan mở cửa."},
        lambda _idx, _outline, _bible: "**" + _words(1200, "nháp") + "**",
        lambda _prev, _bible, _attempt: "* " + _words(1505, "mởrộng") + " ***",
    )
    assert "*" not in result[0]["body"]
    assert "*" not in project["chapters"][0]["body"]

    # Audio script generation and voice synthesis both strip asterisks.
    monkeypatch.setattr(audio_generation_service, "resolve_secret_ref", lambda _ref: "mock-token")
    monkeypatch.setattr(
        audio_generation_service,
        "_request_json",
        lambda _url, _payload, _token, **_kwargs: {
            "choices": [{"message": {"content": "**Mở đầu**\n* " + _words(1501, "word") + " ***"}}]
        },
    )
    script_out = audio_generation_service.generate_audio_preview(
        {"provider": {"vendor": "openai", "base_url": "https://api.example/v1", "auth": {"secret_ref": "env:MOCK"}}, "model": "mock"},
        {"_step": "script"},
        tts_config={"mode": "gtts"},
        output_dir=tmp_path,
    )
    assert "*" not in script_out["script_text"]

    seen_tts = []
    monkeypatch.setattr(audio_generation_service, "_trim_audio_to_preview", lambda _path: 30.0)
    monkeypatch.setattr(
        "src.backend.gtts_provider.synthesize_preview",
        lambda text, *, language, output_path: (
            seen_tts.append(text),
            output_path.write_bytes(b"mp3"),
            {"language": language},
        )[2],
    )
    audio_generation_service.generate_audio_preview(
        {"provider": {"vendor": "openai", "base_url": "https://api.example/v1", "auth": {"secret_ref": "env:MOCK"}}, "model": "mock"},
        {"_step": "voice", "script_text": "* Lan **mở** cửa ***"},
        tts_config={"mode": "gtts", "language": "vi"},
        output_dir=tmp_path,
    )
    assert seen_tts == ["Lan mở cửa"]
