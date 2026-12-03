# ic-papers stack

Isolated Neo4j stack for scientific papers (Mathpix MMD/PDF), chunk embeddings, and Notes.

## Setup

1. Create stack **ic-papers** (Streamlit or `Neo4jDockerService.create`).
2. **Settings** → ic-papers: `OPENAI_API_KEY`, `OPENAI_EMBEDDING_MODEL` (default `text-embedding-3-large`), `OPENAI_EMBEDDING_DIMENSIONS` (default `3072`), `MATHPIX_APP_ID`, `MATHPIX_APP_KEY`.
3. Claude Desktop: `neo4j-ondemand --stack ic-papers --idle-minutes 15` (write via `stack.control.json`).

## Data layout

- Graph: `Paper`, `Author`, `Venue`, `Chunk`, `Note`
- Files: `library/ic-papers/<paperId>/source.mmd` (+ optional `source.pdf`) — gitignored
- Backups: `backups/ic-papers/` (offline dumps)

## Ingestion

- **Streamlit → ic-papers library**: upload `.mmd`/`.md` or PDF (Mathpix if keys set)
- **Claude MCP**: `ingest_mmd`, `ingest_pdf`, `add_note`, `search_chunks`, `get_paper` (+ neo4j-mcp read tools)

Dedup: DOI first, then normalized title + year. On match, ingest returns `needs_confirmation` until `confirm_merge=true`.

Chunks: section-aware, ~800 tokens, 120 overlap. Embeddings stored on `Chunk` with `embeddingModel` and `embeddingDim`. Without OpenAI key, `embedStatus=pending` — use **Embed pending chunks** on the Streamlit page.

## Safety

First write per gateway session triggers offline backup (same as other stacks). No Cypher text in audit logs.