"""Default database names per stack (no ondemand imports)."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_IDLE_MINUTES = 15
NEO4J_MCP_BINARY = "/usr/local/bin/neo4j-mcp"

WRITE_TOOL = "write-cypher"


@dataclass(frozen=True)
class StackProfile:
    database: str = "neo4j"
    read_only_default: bool = True


STACK_PROFILES: dict[str, StackProfile] = {
    "om-papers": StackProfile(database="neo4j", read_only_default=False),
    "nordicaccointing": StackProfile(database="neo4j", read_only_default=False),
    "videnregnskaber": StackProfile(database="videnregnskaber", read_only_default=False),
    "ic-papers": StackProfile(database="neo4j", read_only_default=False),
}


def profile_for(stack: str) -> StackProfile:
    return STACK_PROFILES.get(stack, StackProfile())