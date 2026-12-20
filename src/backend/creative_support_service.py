"""Lightweight, stateless creative-support sub-agents for story and voice previews.

These helpers analyze only the supplied creative brief in memory. They make no
network calls and never persist input, credentials, or generated guidance.
"""
from __future__ import annotations

from typing import Any

MAX_BRIEF_CHARACTERS = 4000


def _clean(value: Any, limit: int = MAX_BRIEF_CHARACTERS) -> str:
    return " ".join(str(value or "").split())[:limit]


def analyze_context(brief: Any, *, genre: Any = "", scene: Any = "") -> dict[str, Any]:
    """Return actionable context cues (setting, time, situation, scene continuity)."""
    text = _clean(brief)
    genre_text = _clean(genre, 160)
    scene_text = _clean(scene, 500)
    low = (text + " " + scene_text).lower()
    time_cue = next((cue for cue in ("bình minh", "ban ngày", "hoàng hôn", "ban đêm", "nửa đêm", "sáng sớm") if cue in low), "thời điểm chưa nêu rõ")
    place_cue = next((cue for cue in ("trong rừng", "bên bờ biển", "trên đảo", "trong thành phố", "trong căn phòng", "trên núi") if cue in low), "không gian cần được xác lập tự nhiên")
    situation = "duy trì nguyên nhân–hệ quả giữa các hành động và phản ứng" if text else "làm rõ mục tiêu tức thời và trở ngại của cảnh"
    cues = [f"Không gian: {place_cue}.", f"Thời điểm: {time_cue}.", f"Tình huống: {situation}.", "Giữ mạch cảnh liền lạc; không tự ý đổi địa điểm, thời gian hoặc trạng thái nhân vật."]
    if genre_text:
        cues.append(f"Tôn trọng sắc thái thể loại {genre_text} mà không làm lệch sự kiện đã có.")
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
    cues = [f"Theo sát trạng thái cảm xúc của {character_name}: {mood}.", f"Ngữ khí: {tone}.", f"Nhịp điệu: {pacing}.", "Không gán chẩn đoán tâm lý; cảm xúc phải có căn cứ trong tình huống và lời thoại."]
    return {"agent": "psychology", "title": "Sub-agent Tâm lý", "emotion": mood, "tone": tone, "pacing": pacing, "cues": cues, "guidance": " ".join(cues)}


def analyze_summary(brief: Any, *, scene: Any = "") -> dict[str, Any]:
    """Summarize the supplied project brief without adding new story facts."""
    text = _clean(brief)
    scene_text = _clean(scene, 500)
    source = " ".join(part for part in (text, scene_text) if part)
    if not source:
        summary = "Chưa có nội dung dự án để tóm tắt."
    else:
        sentences = [part.strip() for part in source.replace("!", ".").replace("?", ".").split(".") if part.strip()]
        summary = ". ".join(sentences[:3])
        if summary and not summary.endswith((".", "!", "?")):
            summary += "."
    cue = f"Tóm tắt dự án: {summary}"
    return {"agent": "summary", "title": "Sub-agent Tóm tắt", "summary": summary, "cues": [cue], "guidance": cue}


def build_creative_guidance(brief: Any, *, context_enabled: bool = True, psychology_enabled: bool = True,
                           summary_enabled: bool = True, genre: Any = "", character: Any = "", scene: Any = "", emotion: Any = "") -> dict[str, Any]:
    """Run enabled agents independently and return prompt guidance without persistence."""
    agents = []
    if context_enabled:
        agents.append(analyze_context(brief, genre=genre, scene=scene))
    if psychology_enabled:
        agents.append(analyze_psychology(brief, character=character, emotion=emotion))
    if summary_enabled:
        agents.append(analyze_summary(brief, scene=scene))
    return {"agents": agents, "guidance": "\n".join(f"{item['title']}: {item['guidance']}" for item in agents)}
