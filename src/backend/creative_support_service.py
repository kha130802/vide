"""Lightweight, stateless creative-support sub-agents for story and voice previews.

These helpers analyze only the supplied creative brief in memory. They make no
network calls and never persist input, credentials, or generated guidance.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

MAX_BRIEF_CHARACTERS = 4000
MAX_REVIEW_CHARACTERS = 30000
CHAPTER_TARGET_WORD_MIN = 1800
CHAPTER_TARGET_WORD_MAX = 2400
CHAPTER_REVIEW_WARN_WORDS = 1400
BEAT_TARGET_WORD_MIN = 350
BEAT_TARGET_WORD_MAX = 450
CHAPTER_BEAT_COUNT_MIN = 5
CHAPTER_BEAT_COUNT_MAX = 6

PACING_LABELS: tuple[str, ...] = ("chậm", "vừa", "nhanh", "lắng")

PACING_MODES: dict[str, dict[str, str]] = {
    "opening_investigation": {
        "title": "Mở / Điều tra",
        "instruction": "câu vừa, nhịp khoan thai, ưu tiên chi tiết giác quan.",
    },
    "dialogue_confrontation": {
        "title": "Thoại / Đối đầu",
        "instruction": "câu ngắn, ít tả xen giữa, ngắt lượt nhanh.",
    },
    "climax_ending": {
        "title": "Cao trào / Chốt chương",
        "instruction": "cắt bớt liên từ, dồn hành động, dùng câu cụt có chủ đích tạo khoảng nghỉ.",
    },
}

PACING_MODES_RULES = """PACING MODES — 3 CHẾ ĐỘ NHỊP CHỐNG AUDIO "1 MÀU"
- Mở / Điều tra: câu vừa, nhịp khoan thai, ưu tiên chi tiết giác quan.
- Thoại / Đối đầu: câu ngắn, ít tả xen giữa, ngắt lượt nhanh.
- Cao trào / Chốt chương: cắt bớt liên từ, dồn hành động, dùng câu cụt có chủ đích tạo khoảng nghỉ.
Co giãn độ dài câu theo nhãn nhịp (chậm / vừa / nhanh / lắng) gắn trên từng beat của outline_pacing."""

VOICE_SAMPLE_NOTE = (
    "MẪU NHỊP VĂN (chỉ học độ tiết chế, cách chọn từ và góc nhìn; "
    "không sao chép lặp lại cấu trúc câu của đoạn mẫu):"
)

GENRE_VOICE_SAMPLE_NOTE = (
    "MẪU GIỌNG THỂ LOẠI (chỉ học độ tiết chế, cách chọn từ và góc nhìn; "
    "không sao chép lặp lại cấu trúc câu của đoạn mẫu):"
)

# Shared writing rules are plain prompt text and remain provider-neutral.
PHYSICAL_CONTINUITY_RULES = (
    "RÀ SOÁT LOGIC VẬT LÝ LIỀN KỀ: kiểm tra ai đang ở phía nào của cửa/chốt và trạng thái khóa, "
    "niêm phong giữa các câu kế tiếp; người gài chốt từ mặt trong không thể ra hành lang nếu chưa mở/tháo chốt "
    "(trừ khi văn bản báo hiệu rõ điều siêu nhiên). Băng niêm phong còn nguyên thì cửa không thể mở hé trước khi "
    "băng bị cắt/đứt. Vật chứng đã xác định ở phòng A không thể tự xuất hiện ở phòng B nếu chưa có hành động di chuyển "
    "hoặc lời giải thích rõ. Chỉ ghi lỗi khi có câu chữ làm bằng chứng, không suy đoán."
)

CRAFT_RULES = """CRAFT — KỸ THUẬT KỂ CHUYỆN VIDEO/AUDIO
- Thể hiện cảm xúc, động cơ và trở ngại qua hành động, thoại và hình ảnh cụ thể; hạn chế gọi tên cảm xúc thay cho diễn biến.
- Cứ khoảng 200–300 từ cần có hành động, phát hiện hoặc thay đổi tình huống mới; không kéo dài cảnh tĩnh chỉ để đủ số từ.
- Cấm viết chương rỗng tình tiết (“chưa có chuyện gì xảy ra”, độc thoại suông không kèm hành động hoặc hệ quả).
- Trong 300 từ đầu bắt buộc có ít nhất 1 sự cố, vật chứng cụ thể (tên/số/nội dung rõ) hoặc nhân vật phụ tạo xung đột.
- Ở lần đầu nhân vật chính/phụ xuất hiện (đặc biệt Chương 1), lồng tự nhiên 1–2 câu giới thiệu vai trò/chức danh cùng một chi tiết thói quen, trạng thái mệt mỏi hoặc xung đột ngầm; gắn vào hành động/thoại, không tách thành sơ yếu lý lịch.
- Không lặp dày đặc thao tác kiểu biên bản như ghi sổ, chụp ảnh, đo thước trong cùng chương; xen chi tiết cảm giác không gian/cơ thể hoặc đối thoại ngắn để nhịp audio tự nhiên.
- Cấm lặp lại cùng chuỗi động tác (đứng lên/ngồi xuống/nhìn cửa/nhìn giấy) quá 1 lần trong 1 cảnh.
- Giữ logic vị trí và trạng thái vật lý giữa các câu liền kề: người đã gài chốt từ mặt trong không thể bước ra hành lang nếu chưa mở/tháo chốt hoặc có giải thích siêu nhiên; băng niêm phong còn nguyên không thể bị mở hé trước khi bị cắt/đứt; vật chứng đã để tại phòng A không tự xuất hiện ở phòng B nếu chưa có hành động di chuyển hoặc lý giải rõ ràng.
- Không dùng ký tự dấu sao (*) hay định dạng Markdown (*in nghiêng*, **in đậm**, danh sách dấu *) trong văn xuôi vì TTS sẽ đọc ra ký tự.
- Đạo cụ, manh mối, mục tiêu và chữ xuất hiện trong truyện phải được gọi tên/nêu nội dung cụ thể; không viết né như “thứ cần tìm”, “vài từ ngắn ngủi”, “một dòng chữ” nếu chưa trích nội dung.
- Tối ưu TTS: xen câu tả với câu ngắn dưới 10–12 từ ở đoạn căng thẳng, giật mình hoặc đối thoại; tránh câu quá 35–40 từ.
- Với truyện kinh dị/tâm lý: hạn chế độc thoại tự biện luận hoặc giải thích hợp lý dài dòng; đẩy nỗi sợ qua phản ứng ngắn, chi tiết vật lý cụ thể và khoảng lặng. Đan xen câu ngắn tạo căng thẳng với câu vừa dựng không khí; tránh chuỗi câu cụt cùng nhịp.
- Khi kể ngôi thứ nhất, tránh lặp “Tôi” ở đầu câu; ưu tiên lược chủ ngữ hoặc chuyển chủ thể sang cảnh vật, âm thanh, bộ phận cơ thể hay vật thể. Bỏ “tôi thấy/nghe/nhận ra/cảm thấy” nếu không thêm sắc thái riêng."""

ANTI_SLOP_RULES = """ANTI-SLOP — CẤM LỌT VÀO VĂN XUÔI
- Không dùng các nhãn meta/cấu trúc: “mục tiêu tức thời”, “trở ngại là”, “trở ngại lớn nhất”, “hệ quả của”, “mức độ căng thẳng chạm đỉnh”, “khoảnh khắc quyết định”, “ngữ khí”, “trạng thái tâm lý”. Hãy thể hiện ý bằng hành động hoặc thoại tự nhiên.
- Trong cùng một cảnh, không lặp mô-típ cảm giác “tĩnh lặng nghẹt thở”, “lạnh toát sống lưng”, “siết chặt tay”, “run rẩy”, “mồ hôi lạnh”, “bầu không gian đặc quánh” quá một lần; ưu tiên phản ứng cụ thể và đa dạng.
- Tránh sáo ngữ, lời bình giải lặp ý và tính từ cảm giác dùng để lấp độ dài."""

VOICE_SAMPLE = """Mưa gõ lên mái tôn lúc Lan tìm thấy chiếc chìa khóa đồng dưới chân cầu thang. Trên thân chìa có khắc số 17. Cô lau bùn bằng tay áo. Cánh cửa cuối hành lang bật mở trước khi chìa chạm ổ khóa. Lan đứng yên. Từ căn phòng tối, chiếc radio cũ phát đúng giọng mẹ cô: “Đừng xuống tầng hầm.” Rồi tiếng rè nuốt mất câu nói. Lan lùi một bước. Sau lưng, thang máy bắt đầu đi xuống dù bảng điện đã tắt. Cô nhìn con số đỏ đổi từ 3 sang 2. Trong túi áo, chiếc chìa khóa nóng dần. Lan nắm lấy nó, nhưng không rời mắt khỏi cánh cửa đang hé rộng."""

# UI metadata is deliberately kept separate from story_bible/project_state JSON
# contracts. Defaults mirror the existing optional creative-support controls.
CONTINUITY_REVIEW_CHECKLIST = (
    "CHỈ đánh FAIL cứng khi đứt mạch hook nối chương trước; sai tên nhân vật/địa danh/số đạo cụ đã khóa; mâu thuẫn sự kiện thực tế không mang tính siêu nhiên; hoặc lặp lại nguyên cả cảnh hành động đã khép ở chương trước. Sai dù chỉ một tên nhân vật hoặc cách xưng hô đã khóa; Nhảy ngược thời gian hoặc Lặp lại biến cố chính chỉ FAIL khi có bằng chứng rõ ràng và không phải hồi tưởng/ý đồ siêu nhiên.",
    "Không đánh FAIL vì hiện tượng siêu nhiên/bí ẩn có chủ ý hoặc đã được gieo (ví dụ cửa hé mở dù niêm phong còn nguyên, đồng hồ đứng ở một giờ bất thường); coi đó là diễn biến kinh dị, trừ khi có bằng chứng rõ ràng đây là lỗi continuity thực tế ngoài ý đồ thể loại.",
    "Nhân vật nhắc lại, kiểm tra hoặc đối chiếu manh mối/sự kiện cũ (ví dụ xe máy, mũ đỏ, dấu giày) không phải lặp sự kiện. Chỉ FAIL nếu nguyên cả cảnh hành động đã kết thúc được tái diễn như mới.",
    "Góp ý văn phong, nhịp câu, câu ngắn/dài, lặp cách mở câu hoặc mức độ giải thích chỉ là WARN/ghi chú mềm; tuyệt đối không dùng chúng làm lý do FAIL hay yêu cầu viết lại toàn chương.",
    "Ở chương cuối chọn Bad Ending mà còn kết mở, healing/chữa lành hoặc hy vọng an ủi -> FAIL.",
)


def build_continuity_review_prompt(*, story_bible: Any, completed_beats: Any,
                                   previous_chapter_hook: Any, draft: Any,
                                   chapter_index: Any, total_chapters: Any,
                                   ending: Any = "") -> str:
    """Build an independent, fail-closed review prompt for continuation chapters."""
    checklist = "\n".join(f"- {item}" for item in CONTINUITY_REVIEW_CHECKLIST)
    return (
        "SUB-AGENT RÀ SOÁT NỐI CHƯƠNG — kiểm tra độc lập, dựa trên bằng chứng, không suy diễn lỗi.\n"
        f"Đang rà Chương {chapter_index}/{total_chapters}; ending đã chọn: {str(ending or '').strip() or 'không nêu'}.\n"
        "Chỉ PASS/FAIL theo tiêu chí cứng được đánh dấu FAIL trong checklist; thiếu bằng chứng hoặc góp ý chủ quan không phải FAIL. "
        "Góp ý mềm ghi riêng trong warnings và không yêu cầu viết lại toàn chương.\n"
        "CHECKLIST (chỉ tiêu chí ghi rõ FAIL mới là FAIL; các mục còn lại là WARN/ghi chú mềm):\n" + checklist + "\n"
        "STORY BIBLE ĐÃ KHÓA TỪ CHƯƠNG 1 (giữ nguyên dữ liệu, bao gồm tên, xưng hô, địa danh, ngày/thời gian, đạo cụ):\n"
        + json.dumps(story_bible, ensure_ascii=False) + "\n"
        "completed_beats từ Chương 1 đến N-1; đây là lịch sử tham chiếu, không cấm nhân vật nhắc lại/đối chiếu manh mối. "
        "Chỉ không được tái diễn nguyên cả cảnh hành động đã khép:\n"
        + json.dumps(completed_beats, ensure_ascii=False) + "\n"
        "Hook cuối Chương N-1, điểm nối trực tiếp bắt buộc:\n"
        + str(previous_chapter_hook or "") + "\n"
        "Bản thảo Chương N cần rà soát (dữ liệu):\n" + str(draft or "") + "\n\n"
        "Chỉ trả JSON hợp lệ đúng dạng: {\"verdict\":\"PASS|FAIL\",\"failures\":[\"...\"],"
        "\"rewrite_instruction\":\"...\",\"warnings\":[\"...\"],"
        "\"memory_updates\":{\"characters\":[],\"timeline\":{\"chapter_index\":0,\"time_of_day\":\"\",\"timestamp_label\":\"\"},"
        "\"locked_props\":[],\"hooks\":{\"unresolved\":[],\"resolved\":[]}}}. "
        "memory_updates: chỉ trích dữ kiện tường minh trong bản thảo; characters gồm nhân vật mới/đổi trạng thái với name_or_role, gender, pronouns, status, last_seen_chapter; "
        "locked_props gồm name, details, state, location; hooks chỉ ghi unresolved mới mở và resolved đã khép. Không chắc thì để trống. "
        "Khi FAIL cứng, nêu rõ căn cứ và yêu cầu viết lại TOÀN BỘ chương. "
        "Góp ý văn phong chỉ ghi trong warnings, không được đổi verdict thành FAIL hay yêu cầu viết lại; không áp dụng điều kiện POV/ngôi thứ nhất nếu bản thảo không dùng ngôi thứ nhất."
    )


CREATIVE_AGENT_METADATA: dict[str, dict[str, Any]] = {
    "outline_pacing": {
        "title": "Dàn ý & Nhịp truyện",
        "description": "Chốt mở đầu, cao trào và điểm nối trước khi viết chương.",
        "enabled_by_default": True,
    },
    "context": {
        "title": "Bối cảnh",
        "description": "Giữ không gian, thời điểm và diễn tiến cảnh nhất quán.",
        "enabled_by_default": True,
    },
    "psychology": {
        "title": "Tâm lý",
        "description": "Gợi ý cảm xúc, ngữ khí và nhịp thể hiện nhân vật.",
        "enabled_by_default": True,
    },
    "consistency_review": {
        "title": "Rà soát nhất quán",
        "description": "Tìm lặp ý, câu khó đọc TTS và dấu hiệu lệch story bible.",
        "enabled_by_default": False,
    },
    "summary": {
        "title": "Tóm tắt",
        "description": "Tóm lược nội dung được cung cấp, không thêm sự kiện.",
        "enabled_by_default": True,
    },
}


def normalize_tts_text(text: str) -> str:
    """Normalize escaped newlines and technical filenames before speech synthesis."""
    if not isinstance(text, str):
        return text
    normalized = re.sub(r"(?:\\+r)?\\+n", "\n", text, flags=re.IGNORECASE)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    # A broken escape pipeline can leave a lone `n` token at a line boundary.
    normalized = re.sub(r"(?m)^[ \t]*n[ \t]*(?=\n|$)", "", normalized)
    normalized = re.sub(r"(?m)^[ \t]*n(?=[ \t]*\[(?:narrator|nam|hanh)\])", "", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"(?m)^[ \t]*n[ \t]+(?=\S)", "", normalized)
    normalized = re.sub(r"(?i)(\[(?:narrator|nam|hanh)\][ \t]*)n[ \t]+(?=\S)", r"\1", normalized)
    # Remove a stray standalone escape artifact between prose tokens as well as at line starts.
    normalized = re.sub(r"(?i)(?<![\w-])n[ \t]+(?=\[?(?:narrator|nam|hanh)\]?\b)", "", normalized)

    def readable_filename(match: re.Match[str]) -> str:
        words = match.group(1).replace("_", " ").replace("-", " ")
        extension = match.group(2)
        return words + (f" {extension.upper()}" if extension else "")

    normalized = re.sub(
        r"(?<!\w)([\w-]+(?:_[\w-]+)+)(?:\.([A-Za-z0-9]{1,8}))?(?!\w)",
        readable_filename,
        normalized,
    )
    return normalized


def sanitize_tts_text(text: str) -> str:
    """Normalize text and strip asterisk characters that TTS engines read aloud."""
    if not isinstance(text, str):
        return text
    cleaned = normalize_tts_text(text)
    if "*" not in cleaned:
        return cleaned
    cleaned = re.sub(r"(?m)^[ \t]*\*+[ \t]+", "", cleaned)
    cleaned = cleaned.replace("*", "")
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def _clean(value: Any, limit: int = MAX_BRIEF_CHARACTERS) -> str:
    return " ".join(str(value or "").split())[:limit]


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]


def _normalize_resolved_arcs(resolved_arcs: Any) -> list[str]:
    if not isinstance(resolved_arcs, (list, tuple)):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in resolved_arcs:
        cleaned = _clean(item, 240)
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def _resolve_arc_mode(chapter_count: Any = None, arc_mode: Any = None) -> str:
    if isinstance(arc_mode, str) and arc_mode.strip() in {"single_arc", "episodic_arcs"}:
        return arc_mode.strip()
    try:
        if chapter_count is not None and not isinstance(chapter_count, bool) and int(chapter_count) >= 4:
            return "episodic_arcs"
    except (TypeError, ValueError):
        pass
    return "single_arc"


def _build_chapter_beats(anchor: str, target_chapter: int, mode: str, *, opening_arc: bool = False) -> list[dict[str, Any]]:
    beat_words = f"{BEAT_TARGET_WORD_MIN}–{BEAT_TARGET_WORD_MAX}"
    if mode == "episodic_arcs" and opening_arc:
        opening_beats = [
            ("Mở vụ & neo nhân vật", "Mở tại chi tiết đã có; giới thiệu vai trò nhân vật bằng hành động, không kể lý lịch."),
            ("Sự cố đầu tiên", "Cho một sự cố cụ thể làm xáo trộn công việc thường ngày; chưa giải thích hết nguyên nhân."),
            ("Dấu hiệu bất thường thứ nhất", "Gieo một dấu hiệu có thể quan sát được, chưa biến nó thành lời giải."),
            ("Phản ứng & quan hệ", "Cho nhân vật phản ứng hoặc trao đổi ngắn; chỉ hé thêm tối đa một dấu hiệu bất thường nữa."),
            ("Móc mở điều tra", "Kết ở câu hỏi, lựa chọn hoặc hệ quả nhỏ mở đường cho chương sau; chưa đối chất/cao trào/khép vụ."),
        ]
        return [
            {
                "index": index,
                "label": label,
                "pacing_label": ("chậm" if index <= 2 else "vừa" if index <= 4 else "lắng"),
                "pacing_mode": "opening_investigation",
                "target_words": beat_words,
                "goal": goal,
            }
            for index, (label, goal) in enumerate(opening_beats, start=1)
        ]
    base_beats: list[dict[str, Any]] = [
        {
            "index": 1,
            "label": "Mở cảnh & sự cố",
            "pacing_label": "chậm",
            "pacing_mode": "opening_investigation",
            "target_words": beat_words,
            "goal": (
                f"Mở ngay tại chi tiết đã có ({anchor}); trong 300 từ đầu có sự cố, "
                "vật chứng cụ thể (tên/số/nội dung rõ) hoặc nhân vật phụ tạo xung đột."
            ),
        },
        {
            "index": 2,
            "label": "Điều tra / Manh mối mới",
            "pacing_label": "vừa",
            "pacing_mode": "opening_investigation",
            "target_words": beat_words,
            "goal": "Nhân vật kiểm chứng dữ kiện và phát hiện ít nhất 1 manh mối hoặc thay đổi không gian mới.",
        },
        {
            "index": 3,
            "label": "Thoại / Đối chất",
            "pacing_label": "nhanh",
            "pacing_mode": "dialogue_confrontation",
            "target_words": beat_words,
            "goal": "Đối thoại hoặc đối chất mang thông tin mới, làm thay đổi giả thuyết hoặc quan hệ.",
        },
        {
            "index": 4,
            "label": "Bước ngoặt / Cản trở",
            "pacing_label": "nhanh",
            "pacing_mode": "dialogue_confrontation",
            "target_words": beat_words,
            "goal": (
                f"Ở chương {target_chapter}, đẩy mâu thuẫn bằng trở ngại hoặc bước ngoặt mới buộc nhân vật đổi hướng; "
                "không lặp lại chuỗi động tác hoặc tình tiết đã qua."
            ),
        },
    ]
    if mode == "episodic_arcs":
        base_beats.append({
            "index": 5,
            "label": "Cao trào vụ / Đẩy tuyến",
            "pacing_label": "nhanh",
            "pacing_mode": "climax_ending",
            "target_words": beat_words,
            "goal": (
                "Dồn hành động tới lựa chọn có giá hoặc hệ quả rõ ràng; "
                "nếu hết chất liệu đẩy cao trào thì đóng vụ ngay, cấm bôi tình tiết lặp."
            ),
        })
        base_beats.append({
            "index": 6,
            "label": "Chốt cliffhanger / Chuyển nhịp",
            "pacing_label": "lắng",
            "pacing_mode": "climax_ending",
            "target_words": beat_words,
            "goal": "Đi hết beat thì dừng gọn tại cliffhanger hoặc câu hỏi cụ thể nối tiếp chương/vụ kế tiếp.",
        })
    else:
        base_beats.append({
            "index": 5,
            "label": "Cao trào & chốt cliffhanger",
            "pacing_label": "lắng",
            "pacing_mode": "climax_ending",
            "target_words": beat_words,
            "goal": "Chốt lựa chọn có hệ quả rõ ràng rồi dừng gọn tại cliffhanger có căn cứ; không độn chữ suông.",
        })
    return base_beats


def analyze_outline_pacing(brief: Any, *, scene: Any = "", story_bible: Any = None,
                           chapter_index: Any = 1, genre_profile: Any = None,
                           chapter_count: Any = None, total_chapters: Any = None,
                           arc_chapter_index: Any = None, arc_total_chapters: Any = None,
                           arc_mode: Any = None, active_arc: Any = None,
                           resolved_arcs: Any = None) -> dict[str, Any]:
    """Return structured 5–6 beat pacing plan and separate arc/book progress."""
    text = _clean(brief)
    scene_text = _clean(scene, 500)
    source = " ".join(part for part in (text, scene_text) if part)
    sentences = _sentences(source)
    anchor = sentences[0][:180] if sentences else "xung đột hoặc hình ảnh then chốt trong brief"

    def positive_int(value: Any, fallback: int | None = None) -> int | None:
        try:
            parsed = int(value)
            return parsed if parsed > 0 else fallback
        except (TypeError, ValueError):
            return fallback

    target_chapter = positive_int(chapter_index, 1) or 1
    book_total = positive_int(total_chapters, positive_int(chapter_count))
    resolved_mode = _resolve_arc_mode(chapter_count=book_total, arc_mode=arc_mode)
    arc_index = positive_int(arc_chapter_index)
    arc_total = positive_int(arc_total_chapters)
    if resolved_mode == "single_arc":
        arc_index = arc_index or target_chapter
        arc_total = arc_total or book_total
    active_arc_text = _clean(active_arc, 240)
    resolved_list = _normalize_resolved_arcs(resolved_arcs)
    is_arc_opening = resolved_mode == "episodic_arcs" and arc_index == 1
    beats = _build_chapter_beats(anchor, target_chapter, resolved_mode, opening_arc=is_arc_opening)

    # The beats are directions, not new canonical facts; the writer is told to
    # ground each decision in the provided brief and optional bible.
    opening_hook = (
        f"Bắt đầu ngay tại chi tiết đã có: {anchor} Cho nhân vật chạm, nghe hoặc làm điều cụ thể này; "
        "để câu hỏi của cảnh hiện ra qua hành động, tránh kể lể bối cảnh."
    )
    climax = (
        "Đây là chương mở vụ: chưa dồn điều tra, đối chất, cao trào hay khép vụ; chỉ tạo một hệ quả nhỏ có căn cứ."
        if is_arc_opening else
        f"Ở chương {target_chapter}, đưa mâu thuẫn hiện có tới một lựa chọn hoặc hệ quả nhìn thấy được; "
        "không thêm manh mối, đạo cụ hay biến cố ngoài brief/story bible."
    )
    cliffhanger = (
        "Dừng ở câu hỏi, lựa chọn hoặc hệ quả nhỏ mở điều tra; không kết luận vụ hay hé quá một mảnh tuyến chính."
        if is_arc_opening else
        "Dừng ở hệ quả, câu hỏi hoặc lựa chọn cụ thể còn bỏ ngỏ, có căn cứ trong mạch truyện; "
        "không tạo nhân vật hay biến cố mới để gây sốc."
    )
    beat_lines = [
        f"Beat {beat['index']} ({beat['label']}) [nhịp: {beat['pacing_label']} | ~{beat['target_words']} chữ]: {beat['goal']}"
        for beat in beats
    ]
    book_progress = f"{target_chapter}/{book_total}" if book_total is not None else f"{target_chapter}/chưa rõ"
    arc_progress = f"{arc_index}/{arc_total}" if arc_index is not None and arc_total is not None else (
        f"{arc_index}/chưa rõ" if arc_index is not None else "chưa rõ/chưa rõ"
    )
    cues = [
        f"Tiến độ VỤ hiện tại: arc_chapter_index/arc_total_chapters = {arc_progress}; chỉ số này điều khiển nhịp và việc chốt đúng vụ.",
        f"Tiến độ CẢ BỘ: chapter_index/total_chapters = {book_progress}; chỉ số này chỉ điều khiển sợi bí ẩn xuyên suốt.",
        f"Mở đầu: {opening_hook}",
        f"Cao trào: {climax}",
        f"Kết nối: {cliffhanger}",
        (
            f"KPI độ dài đặt tại outline_pacing: {len(beats)} cảnh (beat), mỗi cảnh ~{BEAT_TARGET_WORD_MIN}–{BEAT_TARGET_WORD_MAX} chữ; "
            f"mục tiêu mềm {CHAPTER_TARGET_WORD_MIN}–{CHAPTER_TARGET_WORD_MAX} chữ/chương (ưu tiên chặt chẽ hơn đủ chữ; "
            "đi hết beat thì dừng gọn tại cliffhanger, không độn chữ suông)."
        ),
        "Dàn beat: " + " ".join(beat_lines),
        PACING_MODES_RULES,
    ]
    if resolved_mode == "episodic_arcs":
        cues.append(
            "Chế độ cấu trúc: episodic_arcs — chia co giãn linh hoạt theo tình tiết, không ép số chương bằng nhau. "
            "Dùng arc_chapter_index/arc_total_chapters để ghìm cương và chốt vụ; dùng chapter_index/total_chapters riêng "
            "cho bí ẩn xuyên suốt. Khi arc_chapter_index=1, chỉ mở vụ, neo nhân vật và gieo 1–2 dấu hiệu bất thường; "
            "không dồn điều tra, đối chất, cao trào hoặc kết vụ vào chương này. Ở chương sau hãy tiến triển theo bằng chứng. "
            "Khi vụ kết thúc, chỉ hé một mảnh nhỏ của tuyến chính; chốt vụ đúng theo độ dày tình tiết, không kéo lê."
        )
    else:
        cues.append(
            "Chế độ cấu trúc: single_arc — truyện ngắn, dồn toàn bộ chương vào 1 tuyến/vụ chính."
        )
    if active_arc_text:
        cues.append(f"Vụ/tuyến đang mở (active_arc): {active_arc_text}.")
    if resolved_list:
        cues.append(
            "Vụ/tuyến đã kết thúc (resolved_arcs — chỉ nhắc lại như dữ kiện lịch sử, không điều tra lại): "
            + "; ".join(resolved_list)
        )
    bible_available = isinstance(story_bible, Mapping)
    if bible_available:
        cues.append("Đối chiếu các mốc đã có trong story_bible; không viết lại sự kiện cũ như sự kiện mới.")
    if isinstance(genre_profile, Mapping):
        arc = genre_profile.get("chapter_arc")
        if isinstance(arc, Mapping):
            single_arc = _clean(arc.get("single_arc"), 800)
            episodic_arcs = _clean(arc.get("episodic_arcs"), 800)
            if single_arc or episodic_arcs:
                cues.append(
                    "Mạch thể loại — dùng single_arc khi truyện ngắn (dồn toàn bộ chương vào 1 tuyến/vụ chính); "
                    "episodic_arcs khi truyện dài nhiều vụ nối tiếp (2–4 chương/vụ linh hoạt, không ép số chương bằng nhau). "
                    f"single_arc: {single_arc}; episodic_arcs: {episodic_arcs}"
                )
        elements = genre_profile.get("must_have_elements")
        if isinstance(elements, list):
            required = [item.strip() for item in elements if isinstance(item, str) and item.strip()]
            if required:
                cues.append("Yếu tố thể loại cần hiện diện tự nhiên: " + "; ".join(required[:12]))
    return {
        "agent": "outline_pacing",
        "title": "Sub-agent Dàn ý & Nhịp truyện",
        "opening_hook": opening_hook,
        "climax": climax,
        "cliffhanger": cliffhanger,
        "chapter_index": target_chapter,
        "total_chapters": book_total,
        "arc_chapter_index": arc_index,
        "arc_total_chapters": arc_total,
        "arc_mode": resolved_mode,
        "active_arc": active_arc_text,
        "resolved_arcs": resolved_list,
        "beats": beats,
        "pacing_modes": {key: dict(value) for key, value in PACING_MODES.items()},
        "target_word_range": {"min": CHAPTER_TARGET_WORD_MIN, "max": CHAPTER_TARGET_WORD_MAX},
        "beat_word_range": {"min": BEAT_TARGET_WORD_MIN, "max": BEAT_TARGET_WORD_MAX},
        "review_warn_threshold": CHAPTER_REVIEW_WARN_WORDS,
        "story_bible_available": bible_available,
        "cues": cues,
        "guidance": " ".join(cues),
    }


def analyze_context(brief: Any, *, genre: Any = "", scene: Any = "") -> dict[str, Any]:
    """Return actionable context cues (setting, time, situation, scene continuity)."""
    text = _clean(brief)
    genre_text = _clean(genre, 160)
    scene_text = _clean(scene, 500)
    low = (text + " " + scene_text).lower()
    time_cue = next((cue for cue in ("bình minh", "ban ngày", "hoàng hôn", "ban đêm", "nửa đêm", "sáng sớm") if cue in low), "thời điểm chưa nêu rõ")
    place_cue = next((cue for cue in ("trong rừng", "bên bờ biển", "trên đảo", "trong thành phố", "trong căn phòng", "trên núi") if cue in low), "không gian cần được xác lập tự nhiên")
    situation = "giữ nguyên nhân–hệ quả của hành động hiện tại" if text else "xác lập bằng một hành động quan sát được, không bằng lời giải thích khô cứng"
    cues = [f"Không gian: {place_cue}; dùng một chi tiết vật lý có tên từ brief.",
            f"Thời điểm: {time_cue}; giữ ánh sáng và điều kiện hiện tại.",
            f"Tình huống: {situation}; không đổi địa điểm, thời gian hoặc trạng thái nhân vật."]
    if genre_text:
        cues.append(f"Giữ sắc thái thể loại {genre_text} qua lựa chọn và hành động, không qua chuỗi tính từ.")
    return {"agent": "context", "title": "Sub-agent Bối cảnh", "cues": cues, "guidance": " ".join(cues)}


def analyze_psychology(brief: Any, *, character: Any = "", emotion: Any = "") -> dict[str, Any]:
    """Return non-clinical character emotion, delivery tone, and pacing cues."""
    text = _clean(brief)
    character_name = _clean(character, 120) or "nhân vật"
    explicit = _clean(emotion, 120)
    low = (text + " " + explicit).lower()
    if any(word in low for word in ("sợ", "kinh hoàng", "hoảng")):
        mood, tone, pacing = "lo âu/sợ hãi", "giọng dè chừng, hơi căng nhưng rõ lời", "nhịp ngắn và có khoảng lặng trước tín hiệu nguy hiểm"
    elif any(word in low for word in ("giận", "tức", "phẫn nộ")):
        mood, tone, pacing = "giận dữ", "giọng chắc, nhấn có kiểm soát; tránh hét liên tục", "nhịp dồn ở cao trào rồi ngắt ở ý quan trọng"
    elif any(word in low for word in ("buồn", "mất mát", "chia ly")):
        mood, tone, pacing = "buồn/nuối tiếc", "giọng trầm mềm, tiết chế", "nhịp chậm vừa, để khoảng nghỉ sau câu giàu cảm xúc"
    elif any(word in low for word in ("vui", "hy vọng", "mừng")):
        mood, tone, pacing = "ấm áp/đầy hy vọng", "giọng sáng và tự nhiên, không cường điệu", "nhịp linh hoạt, nhấn vào chuyển biến tích cực"
    else:
        mood, tone, pacing = explicit or "chưa xác định; suy ra từ hành động và lời thoại", "giữ giọng kể tự nhiên, phân biệt lời kể và thoại", "nhịp vừa; tăng tốc ở hành động, chậm lại ở quyết định quan trọng"
    cues = [f"Với {character_name}, thể hiện {mood} bằng một hành động hoặc lựa chọn có căn cứ.",
            f"Trong thoại, dùng giọng {tone}; không giải thích trạng thái thay cho phản ứng.",
            f"Nhịp cảnh: {pacing}; chỉ giữ chi tiết phục vụ quyết định hoặc xung đột."]
    return {"agent": "psychology", "title": "Sub-agent Tâm lý", "emotion": mood, "tone": tone, "pacing": pacing, "cues": cues, "guidance": " ".join(cues)}


def _review_note(category: str, message: str, evidence: str) -> dict[str, str]:
    return {"category": category, "message": message, "evidence": evidence[:240]}


_META_LEAKS = (
    "mục tiêu tức thời", "trở ngại là", "trở ngại lớn nhất", "hệ quả của",
    "mức độ căng thẳng chạm đỉnh", "khoảnh khắc quyết định", "ngữ khí", "trạng thái tâm lý",
)
_SENSORY_MOTIFS = (
    "tĩnh lặng nghẹt thở", "lạnh toát sống lưng", "siết chặt tay", "run rẩy",
    "mồ hôi lạnh", "bầu không gian đặc quánh",
)
_VAGUE_DETAIL_PATTERNS = (
    r"\bdòng chữ\b(?!\s*[:“\"']|\s+(?:ghi|viết|khắc|đọc)\s+[:“\"'])",
    r"\bthứ cần tìm\b", r"\bvài từ ngắn ngủi\b", r"\bmột dòng chữ\b(?!\s*[:“\"'])",
)


_ACTION_SEQUENCES = (
    ("đứng lên", r"\b(?:đứng lên|đứng dậy)\b"),
    ("ngồi xuống", r"\bngồi xuống\b"),
    ("nhìn cửa", r"\bnhìn\s+(?:ra\s+|về\s+(?:phía\s+)?)?(?:cánh\s+)?cửa\b"),
    ("nhìn giấy", r"\bnhìn\s+(?:xuống\s+|vào\s+)?(?:tờ\s+|mảnh\s+|trang\s+)?giấy\b"),
    ("nhìn đồng hồ", r"\bnhìn\s+(?:vào\s+|xuống\s+)?đồng hồ\b"),
    ("bước tới cửa", r"\bbước\s+(?:tới|đến)\s+(?:cánh\s+)?cửa\b"),
)

_LOCKED_DOOR_PATTERN = re.compile(
    r"(?:cửa\s+(?:đã\s+|vẫn\s+|bị\s+)?(?:khóa|khóa chặt|chốt chặt)|"
    r"tay nắm\s+(?:cửa\s+)?(?:vẫn\s+)?không\s+(?:xoay|nhúc nhích|mở)|"
    r"không\s+(?:mở|xoay|kéo)\s+được\s+(?:cửa|tay nắm|chốt|khóa)|"
    r"ổ khóa\s+(?:bị\s+)?kẹt|"
    r"(?:đã\s+)?(?:đóng|khép)\s+(?:chặt\s+)?cửa.{0,50}(?:gài|cài|chốt)\s+(?:then|chốt).{0,35}(?:mặt trong|phía trong)|"
    r"(?:gài|cài|đóng)\s+(?:then|chốt).{0,35}(?:từ\s+)?(?:mặt trong|phía trong))",
    flags=re.IGNORECASE,
)
_DOOR_UNLOCK_PATTERN = re.compile(
    r"(?:mở khóa|phá khóa|bẻ khóa|mở chốt|rút chốt|kéo chốt|tháo chốt|"
    r"vặn chìa|tra chìa|chìa\s+(?:khóa\s+)?khớp|cửa\s+(?:bật|tự)\s+mở|đạp tung cửa|mở được cửa)",
    flags=re.IGNORECASE,
)
_DOOR_EXIT_PATTERN = re.compile(
    r"(?:bước\s+ra\s+(?:ngoài|hành\s+lang)|đi\s+ra\s+(?:ngoài|hành\s+lang)|chạy\s+ra\s+(?:ngoài|hành\s+lang)|thoát\s+ra\s+ngoài|"
    r"ra\s+khỏi\s+(?:phòng|căn phòng|nhà|hành lang)|bước\s+qua\s+(?:cánh\s+)?cửa|"
    r"đi\s+qua\s+(?:cánh\s+)?cửa|mở\s+cửa\s+(?:và\s+)?bước\s+ra)",
    flags=re.IGNORECASE,
)
_BOUND_HANDS_PATTERN = re.compile(
    r"(?:hai tay\s+(?:bị\s+)?trói|tay\s+bị\s+trói|trói chặt\s+(?:hai\s+)?tay)",
    flags=re.IGNORECASE,
)
_UNBOUND_HANDS_PATTERN = re.compile(
    r"(?:cởi trói|thoát trói|dây\s+(?:trói\s+)?đứt|cắt dây|tuột dây|được thả|gỡ dây)",
    flags=re.IGNORECASE,
)
_FREE_HANDS_ACTION_PATTERN = re.compile(
    r"(?:cầm\s+(?:dao|chìa|đèn|điện thoại|súng|bút)|rút\s+(?:chìa|điện thoại|dao)|bấm\s+điện thoại|mở\s+(?:cửa|tủ|hộp))",
    flags=re.IGNORECASE,
)
_CONCESSIVE_PATTERN = re.compile(r"\b(?:dù|mặc dù|dẫu|bất chấp|tự bật|ảo ảnh|siêu nhiên)\b", flags=re.IGNORECASE)


def _locked_fact_findings(text: str, bible: Mapping[str, Any]) -> list[dict[str, str]]:
    """Deterministic, conservative checks for explicit locked facts."""
    findings: list[dict[str, str]] = []
    lowered = text.casefold()
    for character in bible.get("characters", []) if isinstance(bible.get("characters", []), list) else []:
        if not isinstance(character, Mapping):
            continue
        name = _clean(character.get("name") or character.get("name_or_role"), 120)
        pronouns = character.get("pronouns")
        gender = _clean(character.get("gender"), 40).casefold()
        if not name or name.casefold() not in lowered:
            continue
        window = text[max(0, lowered.find(name.casefold()) - 45):lowered.find(name.casefold()) + len(name) + 90]
        locked = [str(item).casefold() for item in pronouns] if isinstance(pronouns, list) else [str(pronouns).casefold()] if pronouns else []
        feminine = gender in {"female", "woman", "nữ", "f"} or any(x in {"cô", "chị", "bà", "she", "her"} for x in locked)
        masculine = gender in {"male", "man", "nam", "m"} or any(x in {"anh", "ông", "chú", "he", "him"} for x in locked)
        if feminine and re.search(rf"\b(?:anh|ông|chú)\s+{re.escape(name)}\b", window, re.IGNORECASE):
            findings.append(_review_note("locked_pronoun", f"Xưng hô của {name} lệch dữ kiện giới tính/đại từ đã khóa.", window))
        elif masculine and re.search(rf"\b(?:cô|chị|bà)\s+{re.escape(name)}\b", window, re.IGNORECASE):
            findings.append(_review_note("locked_pronoun", f"Xưng hô của {name} lệch dữ kiện giới tính/đại từ đã khóa.", window))

    last_timestamp = _clean(bible.get("last_timestamp"), 80)
    time_match = re.search(r"\b([01]?\d|2[0-3])\s*(?:giờ|h)\s*([0-5]?\d)?\b", last_timestamp, re.IGNORECASE)
    current_match = re.search(r"\b([01]?\d|2[0-3])\s*(?:giờ|h)\s*([0-5]?\d)?\b", text, re.IGNORECASE)
    if time_match and current_match and not re.search(r"\b(hồi tưởng|nhớ lại|trước đó|đêm hôm trước|flashback)\b", text, re.IGNORECASE):
        old_hour, new_hour = int(time_match.group(1)), int(current_match.group(1))
        old_period = "sáng" if old_hour < 12 else "chiều" if old_hour < 18 else "đêm"
        new_period = "sáng" if new_hour < 12 else "chiều" if new_hour < 18 else "đêm"
        if old_period == "sáng" and new_period == "đêm" and new_hour >= 20:
            findings.append(_review_note("timeline_reversal", f"Mốc {new_hour} giờ có vẻ quay ngược sau mốc đã khóa {last_timestamp}; cần dấu hồi tưởng hoặc căn cứ chuyển thời gian.", current_match.group(0)))
    for prop in bible.get("locked_props", []) if isinstance(bible.get("locked_props", []), list) else []:
        if not isinstance(prop, Mapping):
            continue
        details = _clean(prop.get("details"), 200)
        numbers = re.findall(r"\b\d{3,}\b", details)
        name = _clean(prop.get("name"), 100)
        if name and name.casefold() in lowered:
            for number in numbers:
                variants = re.findall(rf"\b\d{{{len(number)}}}\b", text)
                if variants and number not in variants:
                    findings.append(_review_note("locked_prop", f"Số hiệu đạo cụ {name} lệch số đã khóa {number}.", text[max(0, lowered.find(name.casefold()) - 50):lowered.find(name.casefold()) + 150]))
                    break
    return findings
_INTACT_SEAL_PATTERN = re.compile(
    r"(?:băng\s+niêm\s+phong|niêm\s+phong|dấu\s+niêm\s+phong).{0,35}(?:còn\s+nguyên|nguyên\s+vẹn|chưa\s+(?:rách|đứt|bị\s+cắt))",
    flags=re.IGNORECASE,
)
_BROKEN_SEAL_PATTERN = re.compile(
    r"(?:băng\s+niêm\s+phong|niêm\s+phong|dấu\s+niêm\s+phong).{0,30}(?:bị\s+cắt|đứt|rách|bong|phá)|(?:cắt|xé|phá)\s+(?:băng\s+)?niêm\s+phong",
    flags=re.IGNORECASE,
)
_OPEN_DOOR_PATTERN = re.compile(r"(?:cửa|cánh\s+cửa).{0,25}(?:mở\s+hé|hé\s+mở|bật\s+mở|mở\s+ra)", flags=re.IGNORECASE)


def _check_physical_contradictions(sentences: list[str]) -> list[dict[str, str]]:
    """Detect conservative adjacent physical-action contradictions."""
    findings: list[dict[str, str]] = []
    for index, current in enumerate(sentences):
        window = sentences[index + 1:index + 3]
        if not window:
            continue
        if _LOCKED_DOOR_PATTERN.search(current):
            unlocked = False
            for following in window:
                if _DOOR_UNLOCK_PATTERN.search(following):
                    unlocked = True
                    break
                if _DOOR_EXIT_PATTERN.search(following) and not _CONCESSIVE_PATTERN.search(following):
                    findings.append(_review_note(
                        "physical_contradiction",
                        "Mâu thuẫn hành động vật lý liền kề: cửa/chốt đang đóng từ phía trong nhưng câu sau lại ra hành lang khi chưa mở/tháo chốt hoặc nêu rõ ngoại lệ.",
                        f"{current} {following}",
                    ))
                    break
            if unlocked:
                continue
        if _INTACT_SEAL_PATTERN.search(current):
            for following in window:
                if _BROKEN_SEAL_PATTERN.search(following):
                    break
                if _OPEN_DOOR_PATTERN.search(following) and not _CONCESSIVE_PATTERN.search(following):
                    findings.append(_review_note(
                        "physical_contradiction",
                        "Mâu thuẫn vật lý liền kề: băng niêm phong còn nguyên nhưng cửa mở hé trước khi có hành động làm đứt/cắt niêm phong.",
                        f"{current} {following}",
                    ))
                    break
        if _BOUND_HANDS_PATTERN.search(current):
            for following in window:
                if _UNBOUND_HANDS_PATTERN.search(following):
                    break
                if _FREE_HANDS_ACTION_PATTERN.search(following) and not _CONCESSIVE_PATTERN.search(following):
                    findings.append(_review_note(
                        "physical_contradiction",
                        "Mâu thuẫn hành động vật lý liền kề: tay đang bị trói nhưng câu sau lại dùng tay thao tác tự do khi chưa cởi trói.",
                        f"{current} {following}",
                    ))
                    break
    return findings


def analyze_consistency_review(draft: Any, *, summary: Any = "", story_bible: Any = None,
                               tts_sentence_word_limit: int = 40, genre_profile: Any = None,
                               planned_beats: Any = None, delivered_beats: Any = None,
                               min_review_words: int = CHAPTER_REVIEW_WARN_WORDS,
                               resolved_arcs: Any = None, ending: Any = "",
                               chapter_index: Any = 1, total_chapters: Any = None,
                               completed_beats: Any = None, previous_chapter_hook: Any = "") -> dict[str, Any]:
    """Return evidence-backed, non-mutating edit notes for a written chapter.

    Checks are evidence-backed and non-mutating: exposed meta labels, repeated
    sensory motifs, repeated physical action sequences, adjacent physical
    contradictions, vague referents, repeated sentences, long TTS sentences,
    missing beats / deep shortfall below ~1.400 words, and clear
    personality/opposite-word collisions are reported. Missing references or
    empty input are represented as metadata, never treated as errors.
    """
    raw_normalized = " ".join(str(draft or "").split())
    draft_word_count = len(raw_normalized.split()) if raw_normalized else 0
    text = raw_normalized[:MAX_REVIEW_CHARACTERS]
    bible = story_bible if isinstance(story_bible, Mapping) else None
    summary_text = _clean(summary)
    if not summary_text and bible is not None:
        plot_summaries = bible.get("plot_summaries", [])
        if isinstance(plot_summaries, list):
            summary_text = _clean(" ".join(
                _clean(item.get("summary")) for item in plot_summaries if isinstance(item, Mapping)
            ))
    notes: list[dict[str, str]] = []
    sentences = _sentences(text)
    try:
        warn_threshold = max(0, int(min_review_words))
    except (TypeError, ValueError):
        warn_threshold = CHAPTER_REVIEW_WARN_WORDS

    if draft_word_count > 0 and draft_word_count < warn_threshold:
        notes.append(_review_note(
            "under_target_length",
            (
                f"Bản nháp có {draft_word_count} chữ, hụt sâu dưới ngưỡng cảnh báo ~{warn_threshold} chữ "
                f"(mục tiêu mềm {CHAPTER_TARGET_WORD_MIN}–{CHAPTER_TARGET_WORD_MAX} chữ/chương). "
                "Cần bổ sung beat/tình tiết mới có ý nghĩa, không độn chữ suông."
            ),
            text[:160],
        ))

    expected_beats: int | None = None
    if isinstance(planned_beats, list):
        expected_beats = len(planned_beats)
        if expected_beats < CHAPTER_BEAT_COUNT_MIN:
            notes.append(_review_note(
                "missing_beats",
                (
                    f"Dàn ý chỉ có {expected_beats} beat; cần {CHAPTER_BEAT_COUNT_MIN}–{CHAPTER_BEAT_COUNT_MAX} "
                    f"beat cụ thể (~{BEAT_TARGET_WORD_MIN}–{BEAT_TARGET_WORD_MAX} chữ/beat)."
                ),
                f"planned_beats={expected_beats}",
            ))
    elif isinstance(planned_beats, int) and not isinstance(planned_beats, bool):
        expected_beats = planned_beats
        if expected_beats < CHAPTER_BEAT_COUNT_MIN:
            notes.append(_review_note(
                "missing_beats",
                (
                    f"Dàn ý chỉ có {expected_beats} beat; cần {CHAPTER_BEAT_COUNT_MIN}–{CHAPTER_BEAT_COUNT_MAX} "
                    f"beat cụ thể (~{BEAT_TARGET_WORD_MIN}–{BEAT_TARGET_WORD_MAX} chữ/beat)."
                ),
                f"planned_beats={expected_beats}",
            ))
    if isinstance(delivered_beats, int) and not isinstance(delivered_beats, bool):
        minimum_expected = expected_beats if expected_beats is not None else CHAPTER_BEAT_COUNT_MIN
        if delivered_beats < minimum_expected:
            notes.append(_review_note(
                "missing_beats",
                f"Bản nháp mới đi qua {delivered_beats}/{minimum_expected} beat; kiểm tra beat bị thiếu trước khi xuất.",
                f"delivered_beats={delivered_beats}, expected={minimum_expected}",
            ))

    for label in _META_LEAKS:
        match = re.search(re.escape(label), text, flags=re.IGNORECASE)
        if match:
            evidence = text[max(0, match.start() - 50):min(len(text), match.end() + 70)]
            notes.append(_review_note(
                "meta_leak", f"Lộ nhãn meta/cấu trúc “{label}”; chuyển ý thành hành động hoặc thoại tự nhiên.", evidence,
            ))

    star_match = re.search(r"\*", text)
    if star_match:
        evidence = text[max(0, star_match.start() - 40):min(len(text), star_match.end() + 60)]
        notes.append(_review_note(
            "tts_readability",
            "Phát hiện ký tự dấu sao (*) trong bản nháp; cần loại bỏ vì TTS sẽ đọc ra thành tiếng.",
            evidence,
        ))

    lowered_text = text.casefold()
    for motif in _SENSORY_MOTIFS:
        matches = list(re.finditer(re.escape(motif), lowered_text))
        # Conservative scene approximation: occurrences within 900 chars of the
        # prior occurrence are treated as one scene; retain only its first use.
        previous_start: int | None = None
        for match in matches:
            if previous_start is not None and match.start() - previous_start <= 900:
                evidence = text[max(0, match.start() - 45):min(len(text), match.end() + 45)]
                notes.append(_review_note(
                    "sensory_motif_repetition",
                    f"Mô-típ cảm giác “{motif}” lặp trong cùng vùng cảnh; giữ tối đa một lần và thay phần còn lại bằng phản ứng cụ thể.",
                    evidence,
                ))
            else:
                previous_start = match.start()

    for action_name, pattern in _ACTION_SEQUENCES:
        matches = list(re.finditer(pattern, lowered_text, flags=re.IGNORECASE))
        previous_start = None
        for match in matches:
            if previous_start is not None and match.start() - previous_start <= 900:
                evidence = text[max(0, match.start() - 45):min(len(text), match.end() + 45)]
                notes.append(_review_note(
                    "action_repetition",
                    f"Động tác “{action_name}” lặp quá 1 lần trong cùng vùng cảnh; thay bằng hành động mang thông tin mới.",
                    evidence,
                ))
            else:
                previous_start = match.start()

    physical_findings = _check_physical_contradictions(sentences)
    notes.extend(physical_findings)
    hard_fact_findings: list[dict[str, str]] = []
    if bible is not None:
        hard_fact_findings = _locked_fact_findings(text, bible)
        notes.extend(hard_fact_findings)

    for pattern in _VAGUE_DETAIL_PATTERNS:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            evidence = text[max(0, match.start() - 50):min(len(text), match.end() + 90)]
            notes.append(_review_note(
                "vague_detail", "Chi tiết/manh mối đang được gọi chung chung; nêu rõ vật gì hoặc trích chính xác nội dung.", evidence,
            ))

    seen: set[str] = set()
    repeated: set[str] = set()
    for sentence in sentences:
        key = re.sub(r"[^\w\s]", "", sentence.casefold(), flags=re.UNICODE)
        key = " ".join(key.split())
        if key and key in seen:
            repeated.add(sentence)
        elif key:
            seen.add(key)
    for sentence in sorted(repeated):
        notes.append(_review_note("repetition", "Câu này bị lặp nguyên văn; cân nhắc giữ một lần hoặc thay bằng diễn biến mới.", sentence))

    try:
        word_limit = max(1, int(tts_sentence_word_limit))
    except (TypeError, ValueError):
        word_limit = 40
    for sentence in sentences:
        word_count = len(sentence.split())
        if word_count > word_limit:
            notes.append(_review_note(
                "tts_readability",
                f"Câu có {word_count} từ; cân nhắc tách tại ranh giới mệnh đề tự nhiên để TTS dễ ngắt nhịp.",
                sentence,
            ))

    if bible is not None:
        characters = bible.get("characters", [])
        if isinstance(characters, list):
            lowered = text.casefold()
            opposite_traits = {
                "tò mò": ("thờ ơ", "không quan tâm"),
                "dũng cảm": ("hèn nhát", "nhút nhát"),
                "điềm tĩnh": ("hoảng loạn", "mất bình tĩnh"),
                "nhút nhát": ("liều lĩnh", "bất chấp nguy hiểm"),
                "trung thành": ("phản bội", "bỏ rơi đồng đội"),
            }
            for character in characters:
                if not isinstance(character, Mapping):
                    continue
                name = _clean(character.get("name"), 120)
                personality = _clean(character.get("personality"), 160).casefold()
                if not name or name.casefold() not in lowered:
                    continue
                near = lowered[max(0, lowered.find(name.casefold()) - 100):lowered.find(name.casefold()) + len(name) + 180]
                for trait, opposites in opposite_traits.items():
                    if trait in personality and any(opposite in near for opposite in opposites):
                        opposite = next(opposite for opposite in opposites if opposite in near)
                        notes.append(_review_note(
                            "character_consistency",
                            f"story_bible mô tả {name} là “{trait}”, nhưng đoạn gần tên nhân vật có dấu hiệu “{opposite}”; kiểm tra xem đây là chuyển biến có chủ ý hay mâu thuẫn.",
                            near,
                        ))
                        break

    if not text:
        cues = ["Chưa có bản nháp để rà soát; không tạo ghi chú suy đoán."]
    elif notes:
        cues = [f"{note['category']}: {note['message']}" for note in notes]
    else:
        cues = ["Không phát hiện lỗi lặp câu, câu quá dài hoặc xung đột tính cách rõ ràng bằng các kiểm tra bảo thủ."]
    cues.append(PHYSICAL_CONTINUITY_RULES)
    if physical_findings:
        cues.append("Đã phát hiện dấu hiệu mâu thuẫn vật lý liền kề; xem evidence trong notes.")
    # Offer low-impact cuts only when a sentence repeats or adds no event-like
    # information beyond a short transition; do not mutate the submitted draft.
    for sentence in sentences:
        if len(sentence.split()) >= 12 and re.search(r"\b(?:im lặng|không nói gì|không có gì xảy ra|chẳng có gì thay đổi)\b", sentence, flags=re.IGNORECASE):
            notes.append(_review_note(
                "possible_cut", "Có thể cắt gọn câu chuyển/tĩnh này nếu không bổ sung hành động, phát hiện hoặc thông tin mới.", sentence,
            ))

    if isinstance(genre_profile, Mapping):
        for forbidden in genre_profile.get("forbidden_cliches", []):
            if not isinstance(forbidden, str) or not forbidden.strip():
                continue
            # Only literal phrase clichés are safe to check automatically;
            # abstract guidance is passed to the reviewing agent as a cue.
            phrase = forbidden.strip()
            if len(phrase.split()) > 5 or any(term in phrase.casefold() for term in ("nhân vật", "công nghệ", "tình yêu", "giải quyết", "xuất hiện")):
                continue
            match = re.search(re.escape(phrase), text, flags=re.IGNORECASE)
            if match:
                evidence = text[max(0, match.start() - 40):min(len(text), match.end() + 60)]
                notes.append(_review_note("genre_cliche", f"Có dấu hiệu sáo ngữ bị hạn chế theo thể loại: {phrase}", evidence))
        tone = genre_profile.get("tone_and_pacing")
        if isinstance(tone, str) and tone.strip():
            cues.append("Đối chiếu nhịp và sắc thái chính: " + tone.strip())
        required_elements = [
            item.strip() for item in genre_profile.get("must_have_elements", [])
            if isinstance(item, str) and item.strip()
        ]
        if required_elements:
            cues.append("Đối chiếu các yếu tố thể loại cần có (đánh giá theo ý nghĩa, không dò nguyên văn): " + "; ".join(required_elements[:12]))
        forbidden_items = [
            item.strip() for item in genre_profile.get("forbidden_cliches", [])
            if isinstance(item, str) and item.strip()
        ]
        if forbidden_items:
            cues.append("Sáo ngữ cần kiểm tra: " + "; ".join(forbidden_items[:12]))
        if notes:
            cues.extend(f"{note['category']}: {note['message']}" for note in notes if note["category"] == "genre_cliche")

    if summary_text:
        if bible is not None:
            characters = bible.get("characters", [])
            if isinstance(characters, list):
                for character in characters:
                    if not isinstance(character, Mapping):
                        continue
                    name = _clean(character.get("name"), 120)
                    if name and name.casefold() in summary_text.casefold() and name.casefold() not in text.casefold():
                        note = _review_note(
                            "summary_alignment",
                            f"Nhân vật {name} xuất hiện trong Tóm tắt nhưng không thấy trong bản nháp; kiểm tra xem mốc nhân vật có bị bỏ sót hay không.",
                            summary_text,
                        )
                        notes.append(note)
                        cues.append(f"{note['category']}: {note['message']}")
        cues.append("Đã nhận Tóm tắt làm mốc tham chiếu; ghi chú chỉ nêu dấu hiệu có bằng chứng, không tự viết lại cốt truyện.")
    if bible is not None:
        cues.append("Đã nhận story_bible.json làm mốc tham chiếu; chỉ báo dấu hiệu rõ ràng, không sửa contract hoặc tự đổi canon.")
    resolved_list = _normalize_resolved_arcs(resolved_arcs)
    if resolved_list:
        cues.append(
            "Kiểm tra resolved_arcs (chỉ nhắc lại như dữ kiện lịch sử, không điều tra lại): "
            + "; ".join(resolved_list)
        )
    ending_key = str(ending or "").strip().casefold()
    is_final = False
    try:
        if total_chapters is not None and int(total_chapters) >= 1:
            is_final = int(chapter_index or 1) >= int(total_chapters)
    except (TypeError, ValueError):
        is_final = False
    is_continuation = False
    try:
        is_continuation = int(chapter_index or 1) >= 2
    except (TypeError, ValueError):
        is_continuation = False
    review_prompt = ""
    if is_continuation:
        checklist = "\n".join(f"- {item}" for item in CONTINUITY_REVIEW_CHECKLIST)
        cues.extend((
            "Continuity review received the locked Story Bible, completed_beats, and previous chapter hook; run the mandatory FAIL checklist.",
            checklist,
        ))
        locked_from_first = bible.get("locked_from_chapter_1") if isinstance(bible, Mapping) else None
        if (not isinstance(locked_from_first, Mapping)
                or locked_from_first.get("chapter_index") != 1):
            notes.append(_review_note("continuity_fail", "FAIL: Story Bible không được khóa từ Chương 1; phải viết lại toàn bộ chương.", "locked_chapter_1 missing"))
        if not isinstance(completed_beats, list) or not completed_beats:
            notes.append(_review_note("continuity_fail", "FAIL: thiếu completed_beats từ các chương trước; phải viết lại toàn bộ chương.", "completed_beats missing"))
        if not str(previous_chapter_hook or "").strip():
            notes.append(_review_note("continuity_fail", "FAIL: thiếu hook cuối chương trước; phải viết lại toàn bộ chương.", "previous_chapter_hook missing"))
        if isinstance(bible, Mapping) and isinstance(completed_beats, list) and str(previous_chapter_hook or "").strip():
            review_prompt = build_continuity_review_prompt(
                story_bible=bible, completed_beats=completed_beats,
                previous_chapter_hook=previous_chapter_hook, draft=draft,
                chapter_index=chapter_index, total_chapters=total_chapters,
                ending=ending,
            )
    if ending_key == "bad ending" and is_final:
        cues.append(
            "Kiểm tra Bad Ending chương cuối: không chấp nhận kết mở, an ủi, chữa lành hay bỏ lửng; "
            "bắt buộc chốt hậu quả bi kịch/mất mát không thể đảo ngược."
        )
        tail = text[-600:] if len(text) > 600 else text
        soft_markers = (
            "bình yên", "thanh thản", "chữa lành", "bắt đầu lại", "ngày mai chưa biết",
            "hẹn gặp lại", "chưa có câu trả lời", "tia hy vọng", "ánh sáng cuối",
            "mỉm cười nhẹ nhõm", "tạm gác lại", "rồi mọi chuyện sẽ ổn",
        )
        for marker in soft_markers:
            match = re.search(re.escape(marker), tail, flags=re.IGNORECASE)
            if match:
                evidence = tail[max(0, match.start() - 40):min(len(tail), match.end() + 60)]
                notes.append(_review_note(
                    "ending_alignment",
                    (
                        f"KHÔNG ĐẠT Bad Ending chương cuối: đoạn kết có dấu hiệu làm mềm/hy vọng/kết mở “{marker}”. "
                        "Yêu cầu viết lại đúng chất bi kịch, hậu quả không thể đảo ngược."
                    ),
                    evidence,
                ))
                break
    return {
        "agent": "consistency_review",
        "title": "Sub-agent Rà soát nhất quán",
        "notes": notes,
        "word_count": draft_word_count,
        "review_warn_threshold": warn_threshold,
        "reviewed_against": {"summary_available": bool(summary_text), "story_bible_available": bible is not None,
                              "completed_beats_available": isinstance(completed_beats, list) and bool(completed_beats),
                              "previous_chapter_hook_available": bool(str(previous_chapter_hook or "").strip())},
        "review_prompt": review_prompt,
        "verdict": "FAIL" if any(note["category"] in {"continuity_fail", "ending_alignment", "locked_pronoun", "timeline_reversal", "locked_prop"} for note in notes) else "PASS",
        "rewrite_required": any(note["category"] in {"continuity_fail", "ending_alignment", "locked_pronoun", "timeline_reversal", "locked_prop"} for note in notes),
        "cues": cues,
        "guidance": " ".join(cues),
    }


def analyze_summary(brief: Any, *, scene: Any = "", active_arc: Any = None,
                    resolved_arcs: Any = None) -> dict[str, Any]:
    """Summarize the supplied project brief without adding new story facts."""
    text = _clean(brief)
    scene_text = _clean(scene, 500)
    source = " ".join(part for part in (text, scene_text) if part)
    if not source:
        summary = "Chưa có nội dung dự án để tóm tắt."
    else:
        summary = ". ".join(_sentences(source)[:3])
        if summary and not summary.endswith((".", "!", "?")):
            summary += "."
    active_arc_text = _clean(active_arc, 240)
    resolved_list = _normalize_resolved_arcs(resolved_arcs)
    # Keep a factual event ledger from supplied sentences only. Entity slots stay
    # empty unless extracted by a caller with canonical structured data.
    events = _sentences(source) if source else []
    canon = {
        "characters": [],
        "locations": [],
        "items": [],
        "events": events,
        "unresolved_clues": [],
        "active_arc": active_arc_text,
        "resolved_arcs": resolved_list,
    }
    cue_parts = [f"Tóm tắt sự kiện đã xảy ra (chỉ từ nội dung được cung cấp): {summary}"]
    if active_arc_text:
        cue_parts.append(f"Vụ/tuyến đang mở (active_arc): {active_arc_text}.")
    if resolved_list:
        cue_parts.append(
            "Vụ/tuyến đã kết thúc (resolved_arcs — chỉ nhắc lại như dữ kiện lịch sử, không điều tra lại): "
            + "; ".join(resolved_list)
        )
    cue = " ".join(cue_parts)
    return {"agent": "summary", "title": "Sub-agent Tóm tắt", "summary": summary,
            "canon": canon, "cues": cue_parts, "guidance": cue}


def build_creative_guidance(brief: Any, *, outline_enabled: bool = True, context_enabled: bool = True,
                            psychology_enabled: bool = True, consistency_enabled: bool = False,
                            summary_enabled: bool = True, genre: Any = "", character: Any = "",
                            scene: Any = "", emotion: Any = "", draft: Any = None,
                            summary: Any = "", story_bible: Any = None,
                            chapter_index: Any = 1, genre_profile: Any = None,
                            chapter_count: Any = None, total_chapters: Any = None,
                            arc_chapter_index: Any = None, arc_total_chapters: Any = None,
                            arc_mode: Any = None, active_arc: Any = None, resolved_arcs: Any = None,
                            planned_beats: Any = None, delivered_beats: Any = None,
                            ending: Any = "", completed_beats: Any = None,
                            previous_chapter_hook: Any = "") -> dict[str, Any]:
    """Run enabled pure helpers in pipeline order; never persist or call a model."""
    agents: list[dict[str, Any]] = []
    if outline_enabled:
        agents.append(analyze_outline_pacing(brief, scene=scene, story_bible=story_bible,
                                             chapter_index=chapter_index, genre_profile=genre_profile,
                                             chapter_count=chapter_count, total_chapters=total_chapters,
                                             arc_chapter_index=arc_chapter_index,
                                             arc_total_chapters=arc_total_chapters,
                                             arc_mode=arc_mode, active_arc=active_arc,
                                             resolved_arcs=resolved_arcs))
    if context_enabled:
        agents.append(analyze_context(brief, genre=genre, scene=scene))
    if psychology_enabled:
        agents.append(analyze_psychology(brief, character=character, emotion=emotion))
    if consistency_enabled:
        review_text = draft if draft is not None else brief
        agents.append(analyze_consistency_review(review_text, summary=summary, story_bible=story_bible,
                                                 genre_profile=genre_profile, planned_beats=planned_beats,
                                                 delivered_beats=delivered_beats, resolved_arcs=resolved_arcs,
                                                 ending=ending, chapter_index=chapter_index,
                                                 total_chapters=total_chapters,
                                                 completed_beats=completed_beats,
                                                 previous_chapter_hook=previous_chapter_hook))
    if summary_enabled:
        summary_source = draft if draft is not None else brief
        agents.append(analyze_summary(summary_source, scene=scene, active_arc=active_arc,
                                      resolved_arcs=resolved_arcs))
    return {"agents": agents, "guidance": "\n".join(f"{item['title']}: {item['guidance']}" for item in agents)}
