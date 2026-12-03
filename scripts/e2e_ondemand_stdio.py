"""E2E: drive neo4j-ondemand over stdio (no Claude). Run from repo root with venv."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent


def _text(result) -> str:
    parts = []
    for block in result.content or []:
        if hasattr(block, "text"):
            parts.append(block.text)
    return "\n".join(parts)


async def run_e2e(stack: str, idle_minutes: float) -> dict:
    gw = ROOT / ".venv" / "bin" / "neo4j-ondemand"
    params = StdioServerParameters(
        command=str(gw),
        args=["--stack", stack, "--read-only", "--idle-minutes", str(idle_minutes)],
        cwd=str(ROOT),
    )
    out: dict = {"stack": stack, "steps": []}

    async with stdio_client(params, errlog=sys.stderr) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=180.0) as session:
            await session.initialize()
            tools = await session.list_tools()
            out["tool_names"] = sorted(t.name for t in tools.tools)
            out["steps"].append("initialize_ok")

            status = await session.call_tool("stack-status", {})
            out["stack_status"] = _text(status)[:500]
            out["steps"].append("stack_status_ok")

            read_res = await session.call_tool(
                "read-cypher",
                {"query": "MATCH (n) RETURN count(n) AS c"},
                read_timeout_seconds=180.0,
            )
            out["read_result"] = _text(read_res)[:800]
            out["read_is_error"] = bool(read_res.is_error)
            out["steps"].append("read_cypher_ok")

            out["write_listed"] = "write-cypher" in out["tool_names"]
            out["write_denied"] = not out["write_listed"]
            out["steps"].append("write_not_advertised_ok")

            await asyncio.sleep(idle_minutes * 60 + 45)

    from neo4j_control.ondemand.lifecycle import status_snapshot

    snap = status_snapshot(stack)
    out["final_docker_status"] = snap.status
    out["final_running"] = snap.running
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stack", default="om-papers")
    parser.add_argument("--idle-minutes", type=float, default=0.2)
    args = parser.parse_args()
    result = asyncio.run(run_e2e(args.stack, args.idle_minutes))
    print(json.dumps(result, indent=2))
    ok = (
        not result.get("read_is_error")
        and result.get("write_denied")
        and result.get("final_docker_status") == "stopped"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())