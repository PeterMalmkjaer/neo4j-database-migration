"""Claude gateway args (re-export stack profiles)."""

from __future__ import annotations

from neo4j_control.stack_profiles import (
    DEFAULT_IDLE_MINUTES,
    NEO4J_MCP_BINARY,
    STACK_PROFILES,
    StackProfile,
    WRITE_TOOL,
    profile_for,
)

__all__ = [
    "DEFAULT_IDLE_MINUTES",
    "NEO4J_MCP_BINARY",
    "STACK_PROFILES",
    "StackProfile",
    "WRITE_TOOL",
    "profile_for",
    "claude_config_snippet",
]


def claude_config_snippet(
    stack: str,
    *,
    gateway_bin: str,
    idle_minutes: int = DEFAULT_IDLE_MINUTES,
    mcp_write_enabled: bool | None = None,
) -> dict:
    args = ["--stack", stack, "--idle-minutes", str(idle_minutes)]
    if mcp_write_enabled is False:
        args.append("--read-only")
    return {
        stack: {
            "command": gateway_bin,
            "args": args,
        }
    }