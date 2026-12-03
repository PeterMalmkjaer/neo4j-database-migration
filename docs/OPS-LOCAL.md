# Local operations — Neo4j Control

## Prerequisites

- Python 3.11+
- Docker Engine + Docker Compose v2 (for start/stop/delete with volumes)
- PyCharm (optional but recommended)

Install from the repo root with a venv:

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -e .
python -m streamlit run app.py --server.port 8517 --server.address 127.0.0.1
```

Without Docker you can still **create**, **list**, and **delete definitions** (compose files + `data/instances.json`). Start/stop require Docker.

## Create an instance

1. Open the Streamlit **Docker lifecycle** page.
2. Choose a **Neo4j Docker image** preset. **Desktop/Aura block-format dumps require an `*-enterprise` image** with `NEO4J_ACCEPT_LICENSE_AGREEMENT=yes` (set automatically for enterprise tags). Community tags are fine for fresh empty stacks only.
3. Enter a name (`demo-local`) and password (≥ 8 chars).
4. Optionally check **Start after create**.
5. Confirm the new row shows Bolt/HTTP ports, image tag, and status `defined` or `running`.

Each instance gets:

- `data/stacks/<name>/docker-compose.yml` (isolated volumes + dedicated `neo4j_net` bridge network)
- `data/stacks/<name>/.env` (ports, `COMPOSE_PROJECT_NAME`, image, `NEO4J_AUTH` — gitignored)
- Registry entry in `data/instances.json`

## Import a `.dump` into an isolated Docker stack

Neo4j Community Edition hosts a single user database named `neo4j` per container. To keep multiple databases isolated, create one Docker stack per logical database.

1. Place `.dump` archives in `dumps/` (gitignored).
2. Ensure **Docker Desktop** is running.
3. Open **Import .dump** in Streamlit (or use the CLI below):
   - Review the scanned `dumps/` table. Dumps smaller than **20 KB** are flagged as likely empty / Bloom-only and require an explicit confirmation checkbox.
   - Pick the target stack name and a matching Neo4j image tag (e.g., `neo4j:2025.11.2-enterprise` for a 2025.11.2 Desktop dump, `neo4j:2025.08.0-enterprise` for 2025.08.0).
   - Keep `NEO4J_IMAGE` in the **project** `.env` unset or aligned with your intent — compose for each stack reads only that stack's `data/stacks/<name>/.env` (parent `NEO4J_IMAGE` is ignored).
   - If the stack name already exists, overwriting requires both checking overwrite and typing the exact stack name.
   - The loader stages a read-only copy as `/dumps/neo4j.dump` (never modifying the original file in `dumps/`) and runs `neo4j-admin database load neo4j --from-path=/dumps --overwrite-destination=true`.
   - With **Verify Bolt** enabled (default), the stack starts briefly, counts nodes/relationships + labels via Bolt, records them in `data/instances.json`, and stops cleanly (on-demand).

CLI equivalent (once Docker Desktop is running):

```bash
source .venv/bin/activate
python -m neo4j_control.services.dump_loader \
  --dump dumps/videnregnskaber-2026-10-20T15-39-40.dump \
  --name videnregnskaber \
  --image neo4j:2025.11.2-enterprise
```

## Start / stop / verify

- **Start** runs `docker compose up -d` in the stack dir, then probes Bolt (`RETURN 1`) when the driver can connect.
- **Verify** (on running instances) connects over Bolt and records exact node/relationship counts and labels to `data/instances.json`, `logs/app.log`, and `logs/audit.log`.
- **Stop** runs `docker compose stop` (volumes retained).

## Delete (typed confirm)

1. Expand **Delete `<name>`**.
2. Type the exact instance name.
3. Choose whether to remove Docker volumes (default: yes).
4. Click **Delete permanently**.

This runs `docker compose down [-v]`, removes the stack directory, and drops the registry entry. An audit line is appended to `logs/audit.log`.

## Ports

Default bases (from `.env` / `.env.example`):

| Service | Base |
|---------|------|
| Bolt | 7687 |
| HTTP | 7474 |

Each additional instance adds +10 to both ports.

## Image pin

Default: `NEO4J_IMAGE=neo4j:2025.11.2-community` (override in project `.env` or pick per-stack in UI).

Verified Docker Hub community tags (`amd64` + `arm64`):

- `neo4j:2025.11.2-community`
- `neo4j:2025.08.0-community`
- `neo4j:5.26.0-community`
- `neo4j:5.24.2-community` (note: `5.24.0` is not published on Docker Hub; `5.24.2-community` matches Desktop 5.24.0's `block-block-1.1` store format)

## MCP on demand

Claude uses `neo4j-ondemand` (stdio gateway) — see [MCP-ONDEMAND.md](MCP-ONDEMAND.md). Stacks start on first tool call and stop after idle timeout. Use Streamlit **MCP on demand** for status and the Claude Desktop config snippet.

## Backups

Offline dumps: `backups/<stack>/<timestamp>.dump` (+ `.sha256`, `manifest.jsonl`). Create or restore from Streamlit **Backups**. First `write-cypher` in a gateway session triggers an automatic backup when write is enabled in `stack.control.json`.

## Logs

| File | Purpose |
|------|---------|
| `logs/app.log` | Structured app log (rotating) |
| `logs/audit.log` | Append-only JSON Lines audit trail (`ondemand.*` actions) |

## CLI smoke (optional)

```bash
# From project root, with venv active
python -c "from neo4j_control.services.docker_neo4j import Neo4jDockerService; \
s=Neo4jDockerService(); print([i.name for i in s.list_instances()])"
```
