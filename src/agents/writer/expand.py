"""Chapter expansion checks; model invocation is injected by the caller."""
from __future__ import annotations

from collections import Counter
from typing import Any, Callable, Mapping

from ..wordcount import CHAPTER_WORD_FAIL_THRESHOLD, MIN_CHAPTER_WORD_COUNT, count_words
from ...backend.creative_support_service import (
    ANTI_SLOP_RULES,
    CRAFT_RULES,
    PACING_MODES_RULES,
    VOICE_SAMPLE,
    VOICE_SAMPLE_NOTE,
    sanitize_tts_text,
)

EXPAND_ATTEMPTS_MAX = 3

EXPANSION_PROMPT_RULES = f"""MỞ RỘNG CHƯƠNG — GIỮ MẠCH VÀ TĂNG DIỄN BIẾN
Mở rộng bản nháp thành toàn bộ chương hoàn chỉnh, tối thiểu {MIN_CHAPTER_WORD_COUNT} từ theo cách đếm khoảng trắng (mục tiêu mềm 1.800–2.400 chữ khi đi hết 5–6 beat; ưu tiên chặt chẽ hơn đủ chữ, không độn chữ suông). Nếu bản hiện tại còn ngắn, phải thêm diễn biến phụ có căn cứ, thoại có mục đích, phát hiện và chi tiết cụ thể mới; ưu tiên thêm hành động, lời thoại và hệ quả rõ ràng. Không chèn thêm tính từ cảm giác để lấp độ dài; không nhắc lại, diễn đạt lại hay kéo dài câu/ý đã có. Giữ nguyên canon, ngôi kể và giọng văn của bản nháp; chỉ trả toàn bộ nội dung chương.

{CRAFT_RULES}

{PACING_MODES_RULES}

{ANTI_SLOP_RULES}

{VOICE_SAMPLE_NOTE}
{VOICE_SAMPLE}"""


class ExpansionRejectedError(ValueError):
    """Expansion did not add meaningful, non-repeated content."""


def _safe_failure_reason(exc: Exception, attempt: int) -> str:
    """Describe provider failures without copying potentially sensitive error text."""
    status = next((getattr(exc, field, None) for field in ("status_code", "status", "code")
                   if isinstance(getattr(exc, field, None), int)), None)
    name = type(exc).__name__
    lowered = name.lower()
    detail = str(exc).lower()
    if name == "_SafeAPIError":
        cause = str(exc)
    elif status is not None:
        cause = f"HTTP {status}"
    elif "timeout" in lowered or "timeout" in detail or "timed out" in detail:
        cause = "timeout"
    elif any(marker in lowered for marker in ("api", "http", "connection", "network")):
        cause = "lỗi API/kết nối ({name})"
    else:
        cause = f"lỗi {name}"
    return f"Lượt mở rộng {attempt} thất bại: {cause}. Kiểm tra API, quyền truy cập và kết nối."


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in text.replace("!", ".").replace("?", ".").split(".") if part.strip()]


def _validate_expansion(previous: str, candidate: str) -> None:
    if not isinstance(candidate, str) or not candidate.strip():
        raise ExpansionRejectedError("expanded chapter body is empty")
    prior = Counter(sentence.casefold() for sentence in _sentences(previous))
    expanded = Counter(sentence.casefold() for sentence in _sentences(candidate))
    if expanded and all(sentence in prior for sentence in expanded):
        raise ExpansionRejectedError("expansion only repeats existing sentences")
    if count_words(candidate) <= count_words(previous):
        raise ExpansionRejectedError("expansion did not add meaningful content")


def expand_chapter(
    chapter: dict[str, Any],
    story_bible: Mapping[str, Any],
    expander: Callable[[str, Mapping[str, Any], int], str],
    *,
    prompt_rules: str = EXPANSION_PROMPT_RULES,
) -> dict[str, Any]:
    """Expand chapter to threshold, with no more than three provider attempts.

    The callback receives existing body, story-bible data, and 1-based attempt.
    Inputs are passed as values so callers can place them in untrusted-data
    delimiters rather than interpolate them into system instructions.
    """
    if chapter.get("status") == "completed":
        return chapter
    body = chapter.get("body", "")
    if not isinstance(body, str):
        raise ValueError("chapter body must be text")
    count = count_words(body)
    chapter["word_count"] = count
    if count > CHAPTER_WORD_FAIL_THRESHOLD:
        chapter.update(status="completed", expand_attempts=0)
        return chapter

    attempts = chapter.get("expand_attempts", 0)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or not 0 <= attempts <= EXPAND_ATTEMPTS_MAX:
        raise ValueError("expand_attempts must be an integer from 0 to 3")
    while count < MIN_CHAPTER_WORD_COUNT and attempts < EXPAND_ATTEMPTS_MAX:
        attempts += 1
        expansion_context = dict(story_bible)
        expansion_context["_expansion_prompt_rules"] = prompt_rules
        expansion_context["_expansion_target_words"] = MIN_CHAPTER_WORD_COUNT
        expansion_context["_expansion_current_words"] = count
        try:
            candidate = expander(body, expansion_context, attempts)
            if isinstance(candidate, str):
                candidate = sanitize_tts_text(candidate)
            _validate_expansion(body, candidate)
        except Exception as exc:
            failure_reason = _safe_failure_reason(exc, attempts)
            chapter.update(body=body, word_count=count, status="failed", expand_attempts=attempts)
            if isinstance(exc, ExpansionRejectedError):
                raise
            raise RuntimeError(failure_reason) from exc
        body = candidate
        count = count_words(body)
        chapter.update(body=body, word_count=count, status="expanding", expand_attempts=attempts)
    if count >= MIN_CHAPTER_WORD_COUNT:
        chapter.update(status="completed", word_count=count, expand_attempts=attempts)
    else:
        chapter.update(status="failed_short", word_count=count, expand_attempts=attempts)
    return chapter
