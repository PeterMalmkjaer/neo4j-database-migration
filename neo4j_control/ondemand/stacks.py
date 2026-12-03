"""Known stack defaults (database name, Claude gateway flags)."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_IDLE_MINUTES = 15
NEO4J_MCP_BINARY = "/usr/local/bin/neo4j-mcp"

WRITE_TOOL = "write-cypher"
READ_TOOLS = frozenset({"get-schema", "read-cypher", "list-gds-procedures", "stack-status"})


@dataclass(frozen=True)
class StackProfile:
    database: str = "neo4j"
    read_only_default: bool = True


STACK_PROFILES: dict[str, StackProfile] = {
    "om-papers": StackProfile(database="neo4j", read_only_default=True),
    "nordicaccointing": StackProfile(database="neo4j", read_only_default=True),
    "videnregnskaber": StackProfile(database="videnregnskaber", read_only_default=True),
}


def profile_for(stack: str) -> StackProfile:
    return STACK_PROFILES.get(stack, StackProfile())


def claude_config_snippet(stack: str, *, gateway_bin: str, idle_minutes: int = DEFAULT_IDLE_MINUTES) -> dict:
    prof = profile_for(stack)
    args = ["--stack", stack, "--idle-minutes", str(idle_minutes)]
    if prof.read_only_default:
        args.append("--read-only")
    return {
        stack: {
            "command": gateway_bin,
            "args": args,
        }
    }