"""ic-papers stack id and defaults."""

from __future__ import annotations

IC_PAPERS_STACK = "ic-papers"

DEFAULT_EMBED_MODEL = "text-embedding-3-large"
DEFAULT_EMBED_DIM = 3072
CHUNK_TARGET_TOKENS = 800
CHUNK_OVERLAP_TOKENS = 120
CHARS_PER_TOKEN = 4

WRITE_MUTATION_TOOLS = frozenset(
    {
        "write-cypher",
        "ingest_mmd",
        "ingest_pdf",
        "add_note",
    }
)

IC_READ_TOOLS = frozenset(
    {
        "search_chunks",
        "get_paper",
        "stack-status",
        "get-schema",
        "read-cypher",
        "list-gds-procedures",
    }
)