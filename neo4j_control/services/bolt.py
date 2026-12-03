"""Bolt readiness probe and count verification for a local Neo4j instance."""

from __future__ import annotations

import socket
import time
from dataclasses import dataclass, field
from typing import Callable

from neo4j import GraphDatabase
from neo4j.exceptions import Neo4jError, ServiceUnavailable


@dataclass(frozen=True)
class BoltVerificationResult:
    ok: bool
    message: str
    node_count: int | None = None
    relationship_count: int | None = None
    labels: list[str] = field(default_factory=list)
    database: str = "neo4j"


def tcp_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def bolt_ready(
    bolt_uri: str,
    password: str,
    *,
    user: str = "neo4j",
    timeout_s: float = 60.0,
    poll_s: float = 2.0,
    on_attempt: Callable[[str], None] | None = None,
) -> tuple[bool, str]:
    """
    Wait until Bolt accepts auth and a trivial query.
    Returns (ok, message).
    """
    deadline = time.monotonic() + timeout_s
    last = "not started"
    while time.monotonic() < deadline:
        try:
            driver = GraphDatabase.driver(bolt_uri, auth=(user, password))
            try:
                driver.verify_connectivity()
                with driver.session() as session:
                    session.run("RETURN 1 AS n").single()
                if on_attempt:
                    on_attempt("ready")
                return True, "Bolt ready"
            finally:
                driver.close()
        except (ServiceUnavailable, Neo4jError, OSError) as exc:
            last = str(exc)
            if on_attempt:
                on_attempt(last)
        time.sleep(poll_s)
    return False, f"Bolt not ready within {timeout_s:.0f}s: {last}"


def bolt_ready_once(bolt_uri: str, password: str, user: str = "neo4j") -> tuple[bool, str]:
    return bolt_ready(bolt_uri, password, user=user, timeout_s=0.1, poll_s=0.05)


def verify_database_counts(
    bolt_uri: str,
    password: str,
    *,
    user: str = "neo4j",
    database: str = "neo4j",
    timeout_s: float = 90.0,
    poll_s: float = 2.0,
) -> BoltVerificationResult:
    """Wait for Bolt readiness and return exact node/relationship counts and labels."""
    ready, msg = bolt_ready(
        bolt_uri,
        password,
        user=user,
        timeout_s=timeout_s,
        poll_s=poll_s,
    )
    if not ready:
        return BoltVerificationResult(ok=False, message=msg, database=database)

    try:
        driver = GraphDatabase.driver(bolt_uri, auth=(user, password))
        try:
            with driver.session(database=database) as session:
                node_rec = session.run("MATCH (n) RETURN count(n) AS c").single()
                rel_rec = session.run("MATCH ()-[r]->() RETURN count(r) AS c").single()
                nodes = int(node_rec["c"]) if node_rec else 0
                rels = int(rel_rec["c"]) if rel_rec else 0
                labels: list[str] = []
                try:
                    lbl_rec = session.run(
                        "CALL db.labels() YIELD label RETURN collect(label) AS labels"
                    ).single()
                    if lbl_rec and lbl_rec["labels"]:
                        labels = sorted(str(x) for x in lbl_rec["labels"])
                except Neo4jError:
                    labels = []
                return BoltVerificationResult(
                    ok=True,
                    message=f"Bolt OK — {nodes:,} nodes, {rels:,} relationships",
                    node_count=nodes,
                    relationship_count=rels,
                    labels=labels,
                    database=database,
                )
        finally:
            driver.close()
    except (ServiceUnavailable, Neo4jError, OSError) as exc:
        return BoltVerificationResult(
            ok=False,
            message=f"Bolt verification failed: {exc}",
            database=database,
        )
