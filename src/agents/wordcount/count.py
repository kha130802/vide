"""Count whitespace-separated words in rendered text, excluding metadata."""
from __future__ import annotations

import re
import unicodedata

CHAPTER_WORD_FAIL_THRESHOLD = 1500
MIN_CHAPTER_WORD_COUNT = 1501


def count_words(body: str) -> int:
    """Count tokens split by Unicode whitespace after normalizing whitespace runs."""
    if not isinstance(body, str):
        raise TypeError("chapter body must be text")
    normalized = " ".join(body.split())
    if not normalized:
        return 0
    # Python whitespace splitting handles Unicode separators; NFC makes rendered
    # text stable without changing the spec's whitespace-delimited token rule.
    normalized = unicodedata.normalize("NFC", normalized)
    return len(re.split(r"\s+", normalized))
