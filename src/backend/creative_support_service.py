"""Lightweight, stateless creative-support sub-agents for story and voice previews.

These helpers analyze only the supplied creative brief in memory. They make no
network calls and never persist input, credentials, or generated guidance.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

MAX_BRIEF_CHARACTERS = 4000

# Shared writing rules are plain prompt text and remain provider-neutral.
CRAFT_RULES = """CRAFT — KỸ THUẬT KỂ CHUYỆN VIDEO/AUDIO
- Thể hiện cảm xúc, động cơ và trở ngại qua hành động, thoại và hình ảnh cụ thể; hạn chế gọi tên cảm xúc thay cho diễn biến.
- Cứ khoảng 200–300 từ cần có hành động, phát hiện hoặc thay đổi tình huống mới; không kéo dài cảnh tĩnh chỉ để đủ số từ.
- Đạo cụ, manh mối, mục tiêu và chữ xuất hiện trong truyện phải được gọi tên/nêu nội dung cụ thể; không viết né như “thứ cần tìm”, “vài từ ngắn ngủi”, “một dòng chữ” nếu chưa trích nội dung.
- Tối ưu TTS: xen câu tả với câu ngắn dưới 10–12 từ ở đoạn căng thẳng, giật mình hoặc đối thoại; tránh câu quá 35–40 từ."""

ANTI_SLOP_RULES = """ANTI-SLOP — CẤM LỌT VÀO VĂN XUÔI
- Không dùng các nhãn meta/cấu trúc: “mục tiêu tức thời”, “trở ngại là”, “trở ngại lớn nhất”, “hệ quả của”, “mức độ căng thẳng chạm đỉnh”, “khoảnh khắc quyết định”, “ngữ khí”, “trạng thái tâm lý”. Hãy thể hiện ý bằng hành động hoặc thoại tự nhiên.
- Trong cùng một cảnh, không lặp mô-típ cảm giác “tĩnh lặng nghẹt thở”, “lạnh toát sống lưng”, “siết chặt tay”, “run rẩy”, “mồ hôi lạnh”, “bầu không gian đặc quánh” quá một lần; ưu tiên phản ứng cụ thể và đa dạng.
- Tránh sáo ngữ, lời bình giải lặp ý và tính từ cảm giác dùng để lấp độ dài."""

VOICE_SAMPLE = """Mưa gõ lên mái tôn lúc Lan tìm thấy chiếc chìa khóa đồng dưới chân cầu thang. Trên thân chìa có khắc số 17. Cô lau bùn bằng tay áo. Cánh cửa cuối hành lang bật mở trước khi chìa chạm ổ khóa. Lan đứng yên. Từ căn phòng tối, chiếc radio cũ phát đúng giọng mẹ cô: “Đừng xuống tầng hầm.” Rồi tiếng rè nuốt mất câu nói. Lan lùi một bước. Sau lưng, thang máy bắt đầu đi xuống dù bảng điện đã tắt. Cô nhìn con số đỏ đổi từ 3 sang 2. Trong túi áo, chiếc chìa khóa nóng dần. Lan nắm lấy nó, nhưng không rời mắt khỏi cánh cửa đang hé rộng."""

# UI metadata is deliberately kept separate from story_bible/project_state JSON
# contracts. Defaults mirror the existing optional creative-support controls.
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


def _clean(value: Any, limit: int = MAX_BRIEF_CHARACTERS) -> str:
    return " ".join(str(value or "").split())[:limit]


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]


def analyze_outline_pacing(brief: Any, *, scene: Any = "", story_bible: Any = None,
                           chapter_index: Any = 1) -> dict[str, Any]:
    """Return three short, non-canonical story beats for the upcoming chapter."""
    text = _clean(brief)
    scene_text = _clean(scene, 500)
    source = " ".join(part for part in (text, scene_text) if part)
    sentences = _sentences(source)
    anchor = sentences[0][:180] if sentences else "xung đột hoặc hình ảnh then chốt trong brief"
    try:
        target_chapter = max(1, int(chapter_index))
    except (TypeError, ValueError):
        target_chapter = 1

    # The beats are directions, not new canonical facts; the writer is told to
    # ground each decision in the provided brief and optional bible.
    opening_hook = (
        f"Bắt đầu ngay tại chi tiết đã có: {anchor} Cho nhân vật chạm, nghe hoặc làm điều cụ thể này; "
        "để câu hỏi của cảnh hiện ra qua hành động, tránh kể lể bối cảnh."
    )
    climax = (
        f"Ở chương {target_chapter}, đưa mâu thuẫn hiện có tới một lựa chọn hoặc hệ quả nhìn thấy được; "
        "không thêm manh mối, đạo cụ hay biến cố ngoài brief/story bible."
    )
    cliffhanger = (
        "Dừng ở hệ quả, câu hỏi hoặc lựa chọn cụ thể còn bỏ ngỏ, có căn cứ trong mạch truyện; "
        "không tạo nhân vật hay biến cố mới để gây sốc."
    )
    cues = [f"Mở đầu: {opening_hook}", f"Cao trào: {climax}", f"Kết nối: {cliffhanger}"]
    bible_available = isinstance(story_bible, Mapping)
    if bible_available:
        cues.append("Đối chiếu các mốc đã có trong story_bible; không viết lại sự kiện cũ như sự kiện mới.")
    return {
        "agent": "outline_pacing",
        "title": "Sub-agent Dàn ý & Nhịp truyện",
        "opening_hook": opening_hook,
        "climax": climax,
        "cliffhanger": cliffhanger,
        "chapter_index": target_chapter,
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


def analyze_consistency_review(draft: Any, *, summary: Any = "", story_bible: Any = None,
                               tts_sentence_word_limit: int = 40) -> dict[str, Any]:
    """Return evidence-backed, non-mutating edit notes for a written chapter.

    Checks are evidence-backed and non-mutating: exposed meta labels, repeated
    sensory motifs or sentences, vague referents, long TTS sentences, and clear
    personality/opposite-word collisions are reported. Missing references or
    empty input are represented as metadata, never treated as errors.
    """
    text = _clean(draft)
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

    for label in _META_LEAKS:
        match = re.search(re.escape(label), text, flags=re.IGNORECASE)
        if match:
            evidence = text[max(0, match.start() - 50):min(len(text), match.end() + 70)]
            notes.append(_review_note(
                "meta_leak", f"Lộ nhãn meta/cấu trúc “{label}”; chuyển ý thành hành động hoặc thoại tự nhiên.", evidence,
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
    # Offer low-impact cuts only when a sentence repeats or adds no event-like
    # information beyond a short transition; do not mutate the submitted draft.
    for sentence in sentences:
        if len(sentence.split()) >= 12 and re.search(r"\b(?:im lặng|không nói gì|không có gì xảy ra|chẳng có gì thay đổi)\b", sentence, flags=re.IGNORECASE):
            notes.append(_review_note(
                "possible_cut", "Có thể cắt gọn câu chuyển/tĩnh này nếu không bổ sung hành động, phát hiện hoặc thông tin mới.", sentence,
            ))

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
    return {
        "agent": "consistency_review",
        "title": "Sub-agent Rà soát nhất quán",
        "notes": notes,
        "reviewed_against": {"summary_available": bool(summary_text), "story_bible_available": bible is not None},
        "cues": cues,
        "guidance": " ".join(cues),
    }


def analyze_summary(brief: Any, *, scene: Any = "") -> dict[str, Any]:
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
    # Keep a factual event ledger from supplied sentences only. Entity slots stay
    # empty unless extracted by a caller with canonical structured data.
    events = _sentences(source) if source else []
    canon = {
        "characters": [],
        "locations": [],
        "items": [],
        "events": events,
        "unresolved_clues": [],
    }
    cue = f"Tóm tắt sự kiện đã xảy ra (chỉ từ nội dung được cung cấp): {summary}"
    return {"agent": "summary", "title": "Sub-agent Tóm tắt", "summary": summary,
            "canon": canon, "cues": [cue], "guidance": cue}


def build_creative_guidance(brief: Any, *, outline_enabled: bool = True, context_enabled: bool = True,
                            psychology_enabled: bool = True, consistency_enabled: bool = False,
                            summary_enabled: bool = True, genre: Any = "", character: Any = "",
                            scene: Any = "", emotion: Any = "", draft: Any = None,
                            summary: Any = "", story_bible: Any = None,
                            chapter_index: Any = 1) -> dict[str, Any]:
    """Run enabled pure helpers in pipeline order; never persist or call a model."""
    agents: list[dict[str, Any]] = []
    if outline_enabled:
        agents.append(analyze_outline_pacing(brief, scene=scene, story_bible=story_bible,
                                             chapter_index=chapter_index))
    if context_enabled:
        agents.append(analyze_context(brief, genre=genre, scene=scene))
    if psychology_enabled:
        agents.append(analyze_psychology(brief, character=character, emotion=emotion))
    if consistency_enabled:
        review_text = draft if draft is not None else brief
        agents.append(analyze_consistency_review(review_text, summary=summary, story_bible=story_bible))
    if summary_enabled:
        summary_source = draft if draft is not None else brief
        agents.append(analyze_summary(summary_source, scene=scene))
    return {"agents": agents, "guidance": "\n".join(f"{item['title']}: {item['guidance']}" for item in agents)}
