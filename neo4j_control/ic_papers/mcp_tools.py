"""MCP tool schemas for ic-papers gateway extension."""

from __future__ import annotations

import mcp_types as types

IC_EXTRA_TOOLS: list[types.Tool] = [
    types.Tool(
        name="ingest_mmd",
        description="Ingest Mathpix Markdown into ic-papers (dedupe on DOI/title+year).",
        inputSchema={
            "type": "object",
            "properties": {
                "mmd_text": {"type": "string", "description": "Full MMD/Markdown content"},
                "confirm_merge": {
                    "type": "boolean",
                    "description": "Merge into duplicate if found",
                    "default": False,
                },
            },
            "required": ["mmd_text"],
        },
    ),
    types.Tool(
        name="ingest_pdf",
        description="Ingest PDF via Mathpix API into ic-papers (requires Mathpix keys).",
        inputSchema={
            "type": "object",
            "properties": {
                "pdf_path": {
                    "type": "string",
                    "description": "Absolute path to PDF on this Mac",
                },
                "confirm_merge": {"type": "boolean", "default": False},
            },
            "required": ["pdf_path"],
        },
    ),
    types.Tool(
        name="add_note",
        description="Create a Note linked to a Paper and/or Chunk.",
        inputSchema={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "paper_id": {"type": "string"},
                "chunk_id": {"type": "string"},
            },
            "required": ["text"],
        },
    ),
    types.Tool(
        name="search_chunks",
        description="Semantic or keyword search over Chunk nodes.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 8},
            },
            "required": ["query"],
        },
    ),
    types.Tool(
        name="get_paper",
        description="Fetch Paper metadata by paper_id.",
        inputSchema={
            "type": "object",
            "properties": {"paper_id": {"type": "string"}},
            "required": ["paper_id"],
        },
    ),
]