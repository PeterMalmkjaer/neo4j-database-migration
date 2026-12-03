"""Gitignored library/ic-papers/ storage."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from neo4j_control.config import PROJECT_ROOT


def library_root() -> Path:
    root = PROJECT_ROOT / "library" / "ic-papers"
    root.mkdir(parents=True, exist_ok=True)
    return root


def slug_id(title: str, doi: str | None = None) -> str:
    if doi:
        safe = re.sub(r"[^a-zA-Z0-9._-]", "_", doi)[:80]
        return safe
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
    return slug or str(uuid.uuid4())[:8]


def store_artifacts(paper_id: str, *, mmd_text: str, pdf_bytes: bytes | None) -> dict[str, str]:
    folder = library_root() / paper_id
    folder.mkdir(parents=True, exist_ok=True)
    mmd_path = folder / "source.mmd"
    mmd_path.write_text(mmd_text, encoding="utf-8")
    paths = {"mmd": str(mmd_path)}
    if pdf_bytes:
        pdf_path = folder / "source.pdf"
        pdf_path.write_bytes(pdf_bytes)
        paths["pdf"] = str(pdf_path)
    return paths