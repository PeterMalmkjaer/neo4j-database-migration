# Neo4j MCP on demand

Claude talks to a **stdio gateway** (`neo4j-ondemand`), not directly to `neo4j-mcp` or a fixed Bolt port.

## Behaviour

1. Claude launches `neo4j-ondemand --stack <name> [--read-only] --idle-minutes 15` (no secrets in config). Write mode is controlled per stack in `data/stacks/<name>/stack.control.json` (Streamlit **Docker lifecycle**).
2. The gateway advertises the same tools as official `neo4j-mcp`, plus `stack-status`.
3. On the **first write** in a gateway session (when write is enabled) — `write-cypher` or ic-papers ingest/note tools — the gateway takes an **offline backup** to `backups/<stack>/<timestamp>.dump` (stop → `neo4j-admin database dump` → restart). The write waits until backup completes. SHA-256 and `backup.create` audit entries are recorded.
4. On the **first** tool call (except `stack-status`), the gateway:
   - runs `docker compose up -d` for that stack;
   - waits for Bolt;
   - spawns `/usr/local/bin/neo4j-mcp` with `NEO4J_*` from `data/stacks/<name>/.env` (password **only** in the child env);
   - forwards the call.
5. After **15 minutes** without tool calls, an auto-started stack is stopped (`docker compose stop`). Manual starts from Streamlit are never auto-stopped.
6. Audit lines go to `logs/audit.log`: `ondemand.*`, `backup.create`, `backup.restore`, `stack.policy` (tool name only — **never** Cypher text).

## Claude Desktop

Use the JSON block from Streamlit **MCP on demand** (or below). Restart Claude Desktop after editing `claude_desktop_config.json`.

Stacks (read-only default):

| Claude key | Stack | Bolt (when up) |
|------------|-------|----------------|
| `om-papers` | om-papers | 7707 |
| `nordicaccointing` | nordicaccointing | 7717 |
| `videnregnskaber` | videnregnskaber | 7697 |
| `ic-papers` | ic-papers (write + ingest tools) | 7727 |

Stack **`ic-papers`** adds MCP tools `ingest_mmd`, `ingest_pdf`, `add_note`, `search_chunks`, `get_paper`. See [IC-PAPERS.md](IC-PAPERS.md).

The old custom `nordisk-accounting` Python server is replaced by the gateway on stack `nordicaccointing` (official `neo4j-mcp` tools only).

## CLI

```bash
source .venv/bin/activate
python -m neo4j_control.cli status om-papers
python -m neo4j_control.cli ensure-running om-papers
python -m neo4j_control.cli stop om-papers
python -m neo4j_control.cli harden-env   # chmod 600 stack .env files
neo4j-ondemand backup om-papers          # offline dump (same as Streamlit Backups page)
```

Backups live under `backups/` (gitignored). Streamlit **Backups** lists, creates, and restores (typed confirm + automatic pre-restore backup). Retention keeps at least the last **10** dumps per stack (configurable per stack, minimum 10).

## Requirements

- Docker Desktop running when tools are used.
- `neo4j-mcp` on PATH (`/usr/local/bin/neo4j-mcp`).
- `pip install -e .` in this repo (installs `mcp` SDK + `neo4j-ondemand` script).
- Stack compose template enables **APOC** (`NEO4J_PLUGINS`) because `neo4j-mcp` `get-schema` needs APOC meta. Recreate or `compose up -d` stacks after pulling template changes.

See [OPS-LOCAL.md](OPS-LOCAL.md) for stack lifecycle.