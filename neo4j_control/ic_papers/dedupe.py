"""Duplicate detection: DOI first, then normalized title + year."""

from __future__ import annotations

from dataclasses import dataclass

from neo4j_control.ic_papers.mmd_parse import normalize_title


@dataclass(frozen=True)
class DuplicateMatch:
    paper_id: str
    title: str
    match_type: str
    doi: str | None = None
    year: int | None = None


FIND_BY_DOI = """
MATCH (p:Paper)
WHERE p.doi IS NOT NULL AND toLower(p.doi) = toLower($doi)
RETURN p.paperId AS paperId, p.title AS title, p.doi AS doi, p.year AS year
LIMIT 1
"""

FIND_BY_TITLE_YEAR = """
MATCH (p:Paper)
WHERE p.titleNorm = $titleNorm AND p.year = $year
RETURN p.paperId AS paperId, p.title AS title, p.doi AS doi, p.year AS year
LIMIT 1
"""


def find_duplicate(session, *, doi: str | None, title: str, year: int | None) -> DuplicateMatch | None:
    if doi:
        rec = session.run(FIND_BY_DOI, doi=doi).single()
        if rec:
            return DuplicateMatch(
                paper_id=rec["paperId"],
                title=rec["title"],
                match_type="doi",
                doi=rec["doi"],
                year=rec["year"],
            )
    if year is not None:
        rec = session.run(
            FIND_BY_TITLE_YEAR,
            titleNorm=normalize_title(title),
            year=year,
        ).single()
        if rec:
            return DuplicateMatch(
                paper_id=rec["paperId"],
                title=rec["title"],
                match_type="title_year",
                doi=rec.get("doi"),
                year=rec["year"],
            )
    return None