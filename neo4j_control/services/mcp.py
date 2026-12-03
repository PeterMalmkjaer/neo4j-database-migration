"""On-demand MCP gateway status for Streamlit (no process management here)."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from neo4j_control.audit import read_audit_tail
from neo4j_control.config import Settings, ensure_runtime_dirs, get_settings
from neo4j_control.ondemand.leases import pid_alive, read_leases
from neo4j_control.ondemand.lifecycle import status_snapshot
from neo4j_control.ondemand.stacks import claude_config_snippet
from neo4j_control.services.stack_policy import load_stack_control
from neo4j_control.services.registry import RegistryError


@dataclass
class StackGatewayView:
    stack: str
    bolt_uri: str
    docker_status: str
    gateway_pids: list[int]
    last_start: str | None
    last_stop: str | None
    claude_snippet: dict


def _gateway_binary() -> str:
    root = Path(__file__).resolve().parent.parent.parent
    venv = root / ".venv" / "bin" / "neo4j-ondemand"
    if venv.is_file():
        return str(venv)
    return str(sys.executable) + " -m neo4j_control.ondemand"


def _last_audit(actions: tuple[str, ...], stack: str, settings: Settings) -> str | None:
    for ev in read_audit_tail(200, settings):
        if ev.get("instance") != stack:
            continue
        if ev.get("action") in actions and ev.get("result") == "ok":
            return ev.get("ts")
    return None


class McpActivator:
    """Read-only view of on-demand gateways configured for Claude."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = ensure_runtime_dirs(settings or get_settings())

    def stack_view(self, stack: str) -> StackGatewayView:
        snap = status_snapshot(stack, self.settings)
        leases = read_leases(self.settings, stack)
        pids = [lease.pid for lease in leases if pid_alive(lease.pid)]
        inst = __import__("neo4j_control.services.docker_neo4j", fromlist=["Neo4jDockerService"]).Neo4jDockerService(
            self.settings
        ).registry.get(stack)
        write_on = load_stack_control(inst).mcp_write_enabled if inst else False
        snippet = claude_config_snippet(
            stack,
            gateway_bin=_gateway_binary(),
            mcp_write_enabled=write_on,
        )
        return StackGatewayView(
            stack=stack,
            bolt_uri=snap.bolt_uri,
            docker_status=snap.status,
            gateway_pids=pids,
            last_start=_last_audit(("ondemand.start", "instance.start"), stack, self.settings),
            last_stop=_last_audit(("ondemand.stop", "instance.stop"), stack, self.settings),
            claude_snippet=snippet,
        )

    def all_views(self) -> list[StackGatewayView]:
        names = sorted(p.name for p in self.settings.stacks_dir.iterdir() if p.is_dir())
        views: list[StackGatewayView] = []
        for name in names:
            try:
                views.append(self.stack_view(name))
            except RegistryError:
                continue
        return views

    def claude_desktop_block(self) -> str:
        blocks: dict = {}
        for view in self.all_views():
            blocks.update(view.claude_snippet)
        return json.dumps({"mcpServers": blocks}, indent=2)