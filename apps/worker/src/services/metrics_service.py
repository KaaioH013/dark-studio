"""Script section metrics derived deterministically on the backend."""

from __future__ import annotations

import math
import re

from ..config import settings
from ..models.script_section import ScriptSection


def count_words(text: str) -> int:
    """Count words by splitting on whitespace."""
    if not text or not text.strip():
        return 0
    return len(re.split(r"\s+", text.strip()))


def estimate_duration_seconds(word_count: int, wpm: int | None = None) -> int:
    """Estimate narration duration in whole seconds (ceil)."""
    if word_count <= 0:
        return 0
    rate = wpm if wpm is not None else settings.script_words_per_minute
    if rate <= 0:
        raise ValueError("words per minute must be positive")
    return int(math.ceil(word_count / rate * 60))


def apply_section_metrics(section: ScriptSection, wpm: int | None = None) -> ScriptSection:
    """Recalculate and persist word/duration metrics on *section*."""
    words = count_words(section.narration)
    section.word_count = words
    section.estimated_duration_seconds = estimate_duration_seconds(words, wpm)
    return section
