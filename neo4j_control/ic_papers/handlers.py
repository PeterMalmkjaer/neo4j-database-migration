"""Dispatch ic-papers MCP tool calls (sync; run in executor from gateway)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from neo4j_control.ic_papers.constants import IC_PAPERS_STACK, WRITE_MUTATION_TOOLS
from neo4j_control.ic_papers.service import (
    IngestError,
    add_note,
    embed_pending,
    get_paper,
    ingest_mmd_text,
    ingest_pdf_path,
    search_chunks,
)


def is_ic_local_tool(name: str) -> bool:
    return name in {
        "ingest_mmd",
        "ingest_pdf",
        "add_note",
        "search_chunks",
        "get_paper",
        "embed_pending",
    }


def is_write_mutation(name: str) -> bool:
    return name in WRITE_MUTATION_TOOLS


def handle_tool(name: str, arguments: dict[str, Any] | None, *, stack: str) -> str:
    if stack != IC_PAPERS_STACK:
        raise IngestError(f"Tool {name} is only available for stack ic-papers")
    args = arguments or {}
    if name == "ingest_mmd":
        result = ingest_mmd_text(
            args["mmd_text"],
            confirm_merge=bool(args.get("confirm_merge")),
        )
    elif name == "ingest_pdf":
        result = ingest_pdf_path(
            Path(args["pdf_path"]).expanduser(),
            confirm_merge=bool(args.get("confirm_merge")),
        )
    elif name == "add_note":
        result = add_note(
            args["text"],
            paper_id=args.get("paper_id"),
            chunk_id=args.get("chunk_id"),
        )
    elif name == "search_chunks":
        result = search_chunks(args["query"], limit=int(args.get("limit", 8)))
    elif name == "get_paper":
        result = get_paper(args["paper_id"])
    elif name == "embed_pending":
        result = embed_pending()
    else:
        raise IngestError(f"Unknown ic-papers tool: {name}")
    return json.dumps(result, ensure_ascii=False, indent=2)