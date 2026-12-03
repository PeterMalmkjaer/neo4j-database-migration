# Neo4j MCP on demand

Claude talks to a **stdio gateway** (`neo4j-ondemand`), not directly to `neo4j-mcp` or a fixed Bolt port.

## Behaviour

1. Claude launches `neo4j-ondemand --stack <name> --read-only --idle-minutes 15` (no secrets in config).
2. The gateway advertises the same tools as official `neo4j-mcp`, plus `stack-status`.
3. On the **first** tool call (except `stack-status`), the gateway:
   - runs `docker compose up -d` for that stack;
   - waits for Bolt;
   - spawns `/usr/local/bin/neo4j-mcp` with `NEO4J_*` from `data/stacks/<name>/.env` (password **only** in the child env);
   - forwards the call.
4. After **15 minutes** without tool calls, an auto-started stack is stopped (`docker compose stop`). Manual starts from Streamlit are never auto-stopped.
5. Audit lines go to `logs/audit.log`: `ondemand.start`, `ondemand.stop`, `ondemand.skip_stop`, `ondemand.call` (tool name only — **never** Cypher text).

## Claude Desktop

Use the JSON block from Streamlit **MCP on demand** (or below). Restart Claude Desktop after editing `claude_desktop_config.json`.

Stacks (read-only default):

| Claude key | Stack | Bolt (when up) |
|------------|-------|----------------|
| `om-papers` | om-papers | 7707 |
| `nordicaccointing` | nordicaccointing | 7717 |
| `videnregnskaber` | videnregnskaber | 7697 |

The old custom `nordisk-accounting` Python server is replaced by the gateway on stack `nordicaccointing` (official `neo4j-mcp` tools only).

## CLI

```bash
source .venv/bin/activate
python -m neo4j_control.cli status om-papers
python -m neo4j_control.cli ensure-running om-papers
python -m neo4j_control.cli stop om-papers
python -m neo4j_control.cli harden-env   # chmod 600 stack .env files
```

## Requirements

- Docker Desktop running when tools are used.
- `neo4j-mcp` on PATH (`/usr/local/bin/neo4j-mcp`).
- `pip install -e .` in this repo (installs `mcp` SDK + `neo4j-ondemand` script).
- Stack compose template enables **APOC** (`NEO4J_PLUGINS`) because `neo4j-mcp` `get-schema` needs APOC meta. Recreate or `compose up -d` stacks after pulling template changes.

See [OPS-LOCAL.md](OPS-LOCAL.md) for stack lifecycle.