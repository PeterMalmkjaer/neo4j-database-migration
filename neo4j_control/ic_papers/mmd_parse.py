"""Parse Mathpix-style Markdown/MMD into bibliographic fields and body."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\])>]+)", re.I)
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
_AUTHOR_LINE = re.compile(
    r"^(?:#+\s*)?(authors?|author)\s*[:.]?\s*$",
    re.I,
)
_TITLE_LINE = re.compile(r"^#\s+(.+)$")


@dataclass
class ParsedMmd:
    title: str
    authors: list[str] = field(default_factory=list)
    venue: str | None = None
    year: int | None = None
    doi: str | None = None
    body: str = ""
    sections: list[tuple[str, str]] = field(default_factory=list)


def _normalize_title(title: str) -> str:
    t = re.sub(r"\s+", " ", title.strip().lower())
    return re.sub(r"[^\w\s-]", "", t)


def normalize_title(title: str) -> str:
    return _normalize_title(title)


def parse_mmd(text: str) -> ParsedMmd:
    lines = text.splitlines()
    title = "Untitled"
    authors: list[str] = []
    venue: str | None = None
    year: int | None = None
    doi = _DOI_RE.search(text)
    doi_str = doi.group(1).rstrip(".,;") if doi else None

    body_start = 0
    for index, line in enumerate(lines):
        m = _TITLE_LINE.match(line.strip())
        if m and index < 30:
            title = m.group(1).strip()
            body_start = index + 1
            break

    i = body_start
    while i < len(lines) and i < body_start + 40:
        raw = lines[i].strip()
        if _AUTHOR_LINE.match(raw):
            i += 1
            while i < len(lines) and lines[i].strip() and not lines[i].startswith("#"):
                part = lines[i].strip().lstrip("-*• ")
                if part:
                    for name in re.split(r"[;,]", part):
                        name = name.strip()
                        if name:
                            authors.append(name)
                i += 1
            body_start = i
            break
        if raw.lower().startswith("venue:") or raw.lower().startswith("journal:"):
            venue = raw.split(":", 1)[1].strip()
        ym = _YEAR_RE.search(raw)
        if ym and year is None:
            year = int(ym.group(0))
        i += 1

    if year is None:
        ym = _YEAR_RE.search(text[:4000])
        if ym:
            year = int(ym.group(0))

    body = "\n".join(lines[body_start:]).strip()
    sections = split_sections(body)
    return ParsedMmd(
        title=title,
        authors=authors,
        venue=venue,
        year=year,
        doi=doi_str,
        body=body,
        sections=sections,
    )


def split_sections(body: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current_title = "body"
    buf: list[str] = []
    for line in body.splitlines():
        if re.match(r"^#{1,3}\s+\S", line):
            if buf:
                sections.append((current_title, "\n".join(buf).strip()))
                buf = []
            current_title = line.lstrip("#").strip()
        else:
            buf.append(line)
    if buf:
        sections.append((current_title, "\n".join(buf).strip()))
    if not sections and body:
        sections.append(("body", body))
    return sections