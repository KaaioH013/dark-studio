from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from ..config import settings


def normalize_content_text(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", text.strip())
    return collapsed


def content_hash(text: str) -> str:
    normalized = normalize_content_text(text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def count_words(text: str) -> int:
    return len(re.findall(r"\S+", text))


def estimate_duration_seconds(word_count: int, words_per_minute: int | None = None) -> int:
    wpm = words_per_minute or settings.words_per_minute
    if wpm <= 0:
        return 0
    return max(1, int(round(word_count / wpm * 60)))


@dataclass
class TextChunk:
    position: int
    content_text: str
    content_hash: str
    token_count: int


def chunk_text(text: str, target_tokens: int | None = None) -> list[TextChunk]:
    target = target_tokens or settings.chunk_target_tokens
    max_chars = max(target * 4, 400)
    normalized = text.strip()
    if not normalized:
        return []

    paragraphs = re.split(r"\n\s*\n", normalized)
    chunks: list[str] = []
    current = ""

    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
        if len(paragraph) <= max_chars:
            current = paragraph
            continue
        sentences = re.split(r"(?<=[.!?])\s+", paragraph)
        current = ""
        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence:
                continue
            candidate = f"{current} {sentence}".strip() if current else sentence
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                while len(sentence) > max_chars:
                    chunks.append(sentence[:max_chars])
                    sentence = sentence[max_chars:]
                current = sentence

    if current:
        chunks.append(current)

    return [
        TextChunk(
            position=index,
            content_text=chunk,
            content_hash=content_hash(chunk),
            token_count=estimate_tokens(chunk),
        )
        for index, chunk in enumerate(chunks)
    ]


UNTRUSTED_BEGIN = "<<<UNTRUSTED_SOURCE_DATA>>>"
UNTRUSTED_END = "<<<END_UNTRUSTED_SOURCE_DATA>>>"


def wrap_untrusted(content: str) -> str:
    return f"{UNTRUSTED_BEGIN}\n{content}\n{UNTRUSTED_END}"
