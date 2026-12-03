"""Section-aware chunking (~800 tokens, 120 overlap)."""

from __future__ import annotations

from neo4j_control.ic_papers.constants import (
    CHARS_PER_TOKEN,
    CHUNK_OVERLAP_TOKENS,
    CHUNK_TARGET_TOKENS,
)
from neo4j_control.ic_papers.mmd_parse import split_sections


def _char_window(tokens: int) -> int:
    return tokens * CHARS_PER_TOKEN


def chunk_text(body: str) -> list[dict]:
    """Return list of {section, index, text}."""
    target = _char_window(CHUNK_TARGET_TOKENS)
    overlap = _char_window(CHUNK_OVERLAP_TOKENS)
    sections = split_sections(body) if body else [("body", "")]
    out: list[dict] = []
    global_index = 0
    for section_name, section_text in sections:
        if not section_text:
            continue
        start = 0
        length = len(section_text)
        while start < length:
            end = min(start + target, length)
            if end < length:
                break_at = section_text.rfind("\n\n", start, end)
                if break_at > start + target // 2:
                    end = break_at
            piece = section_text[start:end].strip()
            if piece:
                out.append(
                    {
                        "section": section_name,
                        "index": global_index,
                        "text": piece,
                    }
                )
                global_index += 1
            if end >= length:
                break
            start = max(end - overlap, start + 1)
    return out