"""Entry: python -m neo4j_control.ondemand  →  neo4j-ondemand stdio gateway."""

from neo4j_control.ondemand.gateway import run_gateway_stdio

if __name__ == "__main__":
    run_gateway_stdio()