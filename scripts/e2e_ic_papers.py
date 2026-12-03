"""E2E: ic-papers stack ingest without OpenAI (embed pending)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "sample_ic_paper.mmd"


def main() -> int:
    from neo4j_control.ic_papers.constants import IC_PAPERS_STACK
    from neo4j_control.ic_papers.service import ingest_mmd_text, search_chunks
    from neo4j_control.ondemand.lifecycle import ensure_running, status_snapshot, stop_stack
    from neo4j_control.services.docker_neo4j import Neo4jDockerService

    svc = Neo4jDockerService()
    if not svc.registry.get(IC_PAPERS_STACK):
        print(json.dumps({"ok": False, "error": "ic-papers stack missing"}))
        return 1

    out: dict = {"steps": []}
    ensure_running(IC_PAPERS_STACK, trigger="e2e")
    out["steps"].append("started")
    mmd = FIXTURE.read_text(encoding="utf-8")
    ing = ingest_mmd_text(mmd, confirm_merge=True, source_label="e2e")
    out["ingest"] = ing
    if not ing.get("ok"):
        print(json.dumps(out, indent=2))
        return 1
    out["steps"].append("ingested")
    hits = search_chunks("Mathpix")
    out["search"] = hits
    out["steps"].append("searched")
    stop_stack(IC_PAPERS_STACK, reason="e2e", force=True)
    snap = status_snapshot(IC_PAPERS_STACK)
    out["final_status"] = snap.status
    print(json.dumps(out, indent=2))
    return 0 if snap.status == "stopped" and ing.get("embed_status") in ("pending", "done") else 1


if __name__ == "__main__":
    raise SystemExit(main())