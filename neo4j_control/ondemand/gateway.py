"""stdio MCP gateway: lazy stack start, proxy neo4j-mcp, idle shutdown."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import mcp_types as types
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.server import lifespan as default_lifespan
from mcp.server.context import ServerRequestContext

from neo4j_control.audit import audit, read_audit_tail
from neo4j_control.config import Settings, ensure_runtime_dirs, get_settings
from neo4j_control.logging_setup import get_logger
from neo4j_control.ondemand.leases import GatewayLease, remove_lease, write_lease
from neo4j_control.ondemand.lifecycle import ensure_running, status_snapshot, stop_stack
from neo4j_control.ic_papers.constants import IC_PAPERS_STACK, WRITE_MUTATION_TOOLS
from neo4j_control.ic_papers.handlers import handle_tool, is_ic_local_tool
from neo4j_control.ic_papers.mcp_tools import IC_EXTRA_TOOLS
from neo4j_control.ondemand.stacks import NEO4J_MCP_BINARY, WRITE_TOOL
from neo4j_control.services.backup import BackupError, create_offline_backup
from neo4j_control.services.docker_neo4j import Neo4jDockerService, read_stack_password
from neo4j_control.services.stack_policy import load_stack_control
from neo4j_control.services.registry import RegistryError

log = get_logger("neo4j_control.ondemand.gateway")

# Tool definitions aligned with neo4j-mcp v1.0.1 (schemas are loose JSON Schema).
_BASE_TOOLS: list[types.Tool] = [
    types.Tool(
        name="get-schema",
        description="List node labels, relationship types, and property keys in the graph.",
        inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
    types.Tool(
        name="read-cypher",
        description="Execute a read-only Cypher query.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Cypher query"},
                "params": {"type": "object", "description": "Query parameters"},
            },
            "required": ["query"],
            "additionalProperties": True,
        },
    ),
    types.Tool(
        name="write-cypher",
        description="Execute a write Cypher query.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Cypher query"},
                "params": {"type": "object", "description": "Query parameters"},
            },
            "required": ["query"],
            "additionalProperties": True,
        },
    ),
    types.Tool(
        name="list-gds-procedures",
        description="List installed GDS procedures when the GDS plugin is present.",
        inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
    types.Tool(
        name="stack-status",
        description="Report on-demand gateway and Docker stack status (does not start the database).",
        inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
]


@dataclass
class GatewayApp:
    stack: str
    read_only: bool
    idle_seconds: float
    settings: Settings
    lease: GatewayLease
    mcp_binary: str = NEO4J_MCP_BINARY
    _child_session: ClientSession | None = field(default=None, repr=False)
    _child_cm: Any = field(default=None, repr=False)
    _auto_started: bool = field(default=False, repr=False)
    _pre_write_backup_done: bool = field(default=False, repr=False)
    _idle_task: asyncio.Task[None] | None = field(default=None, repr=False)
    _closing: bool = field(default=False, repr=False)
    cli_force_read_only: bool = field(default=False, repr=False)

    def touch_lease(self) -> None:
        self.lease.touch()
        write_lease(self.settings, self.lease)

    def advertised_tools(self) -> list[types.Tool]:
        tools = [t for t in _BASE_TOOLS if t.name != WRITE_TOOL or not self.read_only]
        if self.stack == IC_PAPERS_STACK:
            tools.extend(IC_EXTRA_TOOLS)
        return tools

    def _child_env(self, bolt_uri: str) -> dict[str, str]:
        from neo4j_control.services.docker_neo4j import Neo4jDockerService

        svc = Neo4jDockerService(self.settings)
        instance = svc.registry.get(self.stack)
        if not instance:
            raise RegistryError(f"Unknown instance: {self.stack}")
        stack_path = __import__("pathlib").Path(instance.compose_dir)
        password = read_stack_password(stack_path)
        if not password:
            raise RuntimeError(f"Missing NEO4J_AUTH in stack .env for {self.stack}")
        ctrl = load_stack_control(instance)
        env = {
            "NEO4J_URI": bolt_uri,
            "NEO4J_USERNAME": "neo4j",
            "NEO4J_PASSWORD": password,
            "NEO4J_DATABASE": ctrl.database,
            "NEO4J_TELEMETRY": "false",
            "NEO4J_READ_ONLY": "true" if self.read_only else "false",
        }
        # Defensive PATH for docker-launched children (not used by neo4j-mcp itself).
        path = os.environ.get("PATH", "")
        if "/usr/local/bin" not in path.split(":"):
            env["PATH"] = f"/usr/local/bin:{path}" if path else "/usr/local/bin"
        return env

    async def _close_child(self) -> None:
        if self._child_session is not None:
            try:
                await self._child_session.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
            self._child_session = None
        if self._child_cm is not None:
            try:
                await self._child_cm.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
            self._child_cm = None

    async def ensure_child(
        self,
        ctx: ServerRequestContext[Any, Any] | None = None,
        *,
        trigger: str,
    ) -> None:
        if self._child_session is not None:
            return

        async def progress(msg: str) -> None:
            if ctx is not None:
                await ctx.session.report_progress(1, 10, msg)

        await progress(f"Starting Docker stack {self.stack}…")
        loop = asyncio.get_event_loop()
        before = status_snapshot(self.stack, self.settings)
        if before.status != "running":
            self._auto_started = True
            self.lease.auto_started = True
            write_lease(self.settings, self.lease)
        await loop.run_in_executor(
            None,
            lambda: ensure_running(self.stack, settings=self.settings, trigger=trigger),
        )
        snap = status_snapshot(self.stack, self.settings)
        await progress(f"Stack {self.stack} is {snap.status}")

        params = StdioServerParameters(
            command=self.mcp_binary,
            args=[],
            env=self._child_env(snap.bolt_uri),
        )
        self._child_cm = stdio_client(params, errlog=sys.stderr)
        read, write = await self._child_cm.__aenter__()
        self._child_session = ClientSession(read, write, read_timeout_seconds=120.0)
        await self._child_session.__aenter__()
        await self._child_session.initialize()

    async def call_stack_status(self) -> types.CallToolResult:
        snap = status_snapshot(self.stack, self.settings)
        events = read_audit_tail(5, self.settings)
        recent = [e for e in events if e.get("instance") == self.stack][:3]
        lines = [
            f"stack: {snap.name}",
            f"docker_status: {snap.status}",
            f"bolt_uri: {snap.bolt_uri}",
            f"gateway_pid: {os.getpid()}",
            f"read_only: {self.read_only}",
            f"idle_minutes: {self.idle_seconds / 60:.1f}",
            f"child_connected: {self._child_session is not None}",
            f"auto_started: {self._auto_started}",
        ]
        if recent:
            lines.append("recent_audit:")
            for ev in recent:
                lines.append(f"  - {ev.get('action')} {ev.get('result')} @ {ev.get('ts')}")
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="\n".join(lines))]
        )

    async def _ensure_pre_write_backup(
        self,
        ctx: ServerRequestContext[Any, Any] | None,
    ) -> None:
        if self._pre_write_backup_done:
            return

        async def progress(msg: str) -> None:
            if ctx is not None:
                await ctx.session.report_progress(3, 10, msg)

        await progress(f"Creating offline backup of {self.stack} before first write…")
        await self._close_child()
        loop = asyncio.get_event_loop()

        def _run() -> None:
            try:
                create_offline_backup(
                    self.stack,
                    reason="pre_write",
                    trigger="gateway",
                    return_running=True,
                    settings=self.settings,
                )
            except BackupError as exc:
                raise RuntimeError(str(exc)) from exc

        await loop.run_in_executor(None, _run)
        self._pre_write_backup_done = True
        audit(
            "ondemand.pre_write_backup",
            instance=self.stack,
            result="ok",
            detail={"trigger": "write-cypher"},
            settings=self.settings,
        )
        await progress("Backup complete; continuing with write.")

    async def forward_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None,
        ctx: ServerRequestContext[Any, Any],
    ) -> types.CallToolResult:
        if is_ic_local_tool(name):
            return await self._handle_ic_tool(name, arguments, ctx)

        if self.read_only and (name == WRITE_TOOL or name in WRITE_MUTATION_TOOLS):
            audit(
                "ondemand.call",
                instance=self.stack,
                result="denied",
                detail={"tool": name, "reason": "read_only"},
                settings=self.settings,
            )
            return types.CallToolResult(
                content=[
                    types.TextContent(
                        type="text",
                        text="write-cypher is disabled: this gateway runs in read-only mode.",
                    )
                ],
                is_error=True,
            )

        started = time.monotonic()
        try:
            if name in WRITE_MUTATION_TOOLS and not self.read_only:
                await self._ensure_pre_write_backup(ctx)
            await self.ensure_child(ctx, trigger=name)
            assert self._child_session is not None
            result = await self._child_session.call_tool(name, arguments or {})
        except Exception as exc:  # noqa: BLE001
            audit(
                "ondemand.call",
                instance=self.stack,
                result="error",
                detail={"tool": name, "message": str(exc)[:300]},
                settings=self.settings,
            )
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=str(exc))],
                is_error=True,
            )
        duration_ms = int((time.monotonic() - started) * 1000)
        audit(
            "ondemand.call",
            instance=self.stack,
            result="ok" if not result.is_error else "error",
            detail={"tool": name, "duration_ms": duration_ms},
            settings=self.settings,
        )
        return result

    async def _handle_ic_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None,
        ctx: ServerRequestContext[Any, Any],
    ) -> types.CallToolResult:
        read_only_tools = {"search_chunks", "get_paper"}
        if name not in read_only_tools:
            if self.read_only:
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text="Write tools disabled (read-only).")],
                    is_error=True,
                )
            await self._ensure_pre_write_backup(ctx)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: ensure_running(self.stack, settings=self.settings, trigger=name),
        )
        try:
            text = await loop.run_in_executor(
                None,
                lambda: handle_tool(name, arguments, stack=self.stack),
            )
            audit(
                "ondemand.call",
                instance=self.stack,
                result="ok",
                detail={"tool": name, "ic_papers": True},
                settings=self.settings,
            )
            return types.CallToolResult(content=[types.TextContent(type="text", text=text)])
        except Exception as exc:  # noqa: BLE001
            audit(
                "ondemand.call",
                instance=self.stack,
                result="error",
                detail={"tool": name, "message": str(exc)[:300]},
                settings=self.settings,
            )
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=str(exc))],
                is_error=True,
            )

    async def idle_loop(self) -> None:
        while not self._closing:
            await asyncio.sleep(30)
            if self._auto_started:
                stopped, _ = stop_stack(
                    self.stack,
                    reason="idle",
                    settings=self.settings,
                    idle_seconds=self.idle_seconds,
                )
                if stopped:
                    await self._close_child()

    async def shutdown(self) -> None:
        self._closing = True
        if self._idle_task is not None:
            self._idle_task.cancel()
            try:
                await self._idle_task
            except asyncio.CancelledError:
                pass
        await self._close_child()
        if self._auto_started:
            stop_stack(
                self.stack,
                reason="shutdown",
                settings=self.settings,
                idle_seconds=self.idle_seconds,
            )
        remove_lease(self.settings, self.stack, self.lease.pid)


async def _on_list_tools(
    app: GatewayApp,
    _ctx: ServerRequestContext[Any, Any],
    _params: types.PaginatedRequestParams | None,
) -> types.ListToolsResult:
    return types.ListToolsResult(tools=app.advertised_tools())


async def _on_call_tool(
    app: GatewayApp,
    ctx: ServerRequestContext[Any, Any],
    params: types.CallToolRequestParams,
) -> types.CallToolResult:
    app.touch_lease()
    name = params.name
    arguments = params.arguments
    if hasattr(arguments, "items") and arguments is not None:
        arguments = dict(arguments)
    if name == "stack-status":
        result = await app.call_stack_status()
        app.touch_lease()
        return result
    return await app.forward_tool(name, arguments, ctx)


def build_server(app: GatewayApp) -> Server[GatewayApp]:
    return Server(
        f"neo4j-ondemand-{app.stack}",
        version="0.1.0",
        instructions=(
            f"On-demand Neo4j MCP for stack '{app.stack}'. "
            "The database starts on first tool use and stops after idle timeout. "
            "Passwords are never exposed."
        ),
        lifespan=default_lifespan,
        on_list_tools=lambda ctx, params: _on_list_tools(app, ctx, params),
        on_call_tool=lambda ctx, params: _on_call_tool(app, ctx, params),
    )


def run_gateway_stdio(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="neo4j-ondemand")
    parser.add_argument("--stack", required=True, help="Registry stack name")
    parser.add_argument(
        "--read-only",
        action="store_true",
        default=False,
        help="Disable write-cypher and set NEO4J_READ_ONLY=true",
    )
    parser.add_argument(
        "--idle-minutes",
        type=float,
        default=15.0,
        help="Stop auto-started stack after this many minutes idle (default 15)",
    )
    parser.add_argument(
        "--neo4j-mcp",
        default=NEO4J_MCP_BINARY,
        help="Path to neo4j-mcp binary",
    )
    args = parser.parse_args(argv)

    from neo4j_control.services.docker_neo4j import Neo4jDockerService

    if Neo4jDockerService().registry.get(args.stack) is None:
        log.error("Unknown stack: %s", args.stack)
        raise SystemExit(2)

    async def _main() -> None:
        from mcp.server.stdio import stdio_server

        settings = ensure_runtime_dirs()
        lease = GatewayLease(
            pid=os.getpid(),
            stack=args.stack,
            started_at=__import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ).isoformat(),
            last_used=__import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ).isoformat(),
        )
        write_lease(settings, lease)
        svc = Neo4jDockerService(settings)
        inst = svc.registry.get(args.stack)
        if inst is None:
            raise SystemExit(2)
        policy = load_stack_control(inst)
        read_only = args.read_only or not policy.mcp_write_enabled
        app = GatewayApp(
            stack=args.stack,
            read_only=read_only,
            idle_seconds=args.idle_minutes * 60.0,
            settings=settings,
            lease=lease,
            mcp_binary=args.neo4j_mcp,
            cli_force_read_only=args.read_only,
        )
        app._idle_task = asyncio.create_task(app.idle_loop())
        server = build_server(app)
        try:
            async with stdio_server() as (read_stream, write_stream):
                await server.run(
                    read_stream,
                    write_stream,
                    server.create_initialization_options(),
                    raise_exceptions=False,
                )
        finally:
            await app.shutdown()

    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass