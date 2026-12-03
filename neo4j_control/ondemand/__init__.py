"""On-demand Neo4j MCP gateway: start stacks lazily, proxy neo4j-mcp, idle stop."""

from neo4j_control.ondemand.cli import main as cli_main
from neo4j_control.ondemand.gateway import run_gateway_stdio

__all__ = ["cli_main", "run_gateway_stdio"]