"""Ensure stack running / stop with audit (shared by CLI and gateway)."""

from __future__ import annotations

import time
from dataclasses import dataclass

from neo4j_control.audit import audit
from neo4j_control.config import Settings, ensure_runtime_dirs
from neo4j_control.logging_setup import get_logger
from neo4j_control.models import Neo4jInstance
from neo4j_control.services.docker_neo4j import (
    DockerUnavailableError,
    LifecycleError,
    Neo4jDockerService,
)
from neo4j_control.services.registry import RegistryError

from neo4j_control.ondemand.leases import (
    StartLock,
    any_lease_active_within,
    stack_was_auto_started,
)

log = get_logger("neo4j_control.ondemand")


@dataclass
class StatusSnapshot:
    name: str
    bolt_uri: str
    status: str
    bolt_port: int
    running: bool
    message: str


def status_snapshot(stack: str, settings: Settings | None = None) -> StatusSnapshot:
    settings = ensure_runtime_dirs(settings)
    svc = Neo4jDockerService(settings)
    inst = svc.registry.get(stack)
    if not inst:
        raise RegistryError(f"Unknown instance: {stack}")
    inst = svc.refresh_status(inst)
    running = inst.status in ("running", "starting")
    return StatusSnapshot(
        name=stack,
        bolt_uri=inst.bolt_uri,
        status=inst.status,
        bolt_port=inst.bolt_port,
        running=running and inst.status == "running",
        message=inst.last_error or inst.status,
    )


def ensure_running(
    stack: str,
    *,
    wait_bolt: bool = True,
    settings: Settings | None = None,
    trigger: str = "cli",
) -> Neo4jInstance:
    settings = ensure_runtime_dirs(settings)
    svc = Neo4jDockerService(settings)
    inst = svc.registry.get(stack)
    if not inst:
        raise RegistryError(f"Unknown instance: {stack}")

    inst = svc.refresh_status(inst)
    if inst.status == "running":
        audit(
            "ondemand.ensure",
            instance=stack,
            result="already_running",
            detail={"trigger": trigger},
            settings=settings,
        )
        return inst

    started = time.monotonic()
    with StartLock(settings, stack):
        inst = svc.refresh_status(inst)
        if inst.status == "running":
            return inst
        try:
            inst = svc.start(stack, wait_bolt=wait_bolt)
        except (DockerUnavailableError, LifecycleError) as exc:
            audit(
                "ondemand.start",
                instance=stack,
                result="error",
                detail={"trigger": trigger, "message": str(exc)[:500]},
                settings=settings,
            )
            raise
    duration_ms = int((time.monotonic() - started) * 1000)
    audit(
        "ondemand.start",
        instance=stack,
        result="ok" if inst.status == "running" else "partial",
        detail={
            "trigger": trigger,
            "duration_ms": duration_ms,
            "status": inst.status,
        },
        settings=settings,
    )
    return inst


def stop_stack(
    stack: str,
    *,
    reason: str,
    settings: Settings | None = None,
    idle_seconds: float | None = None,
    force: bool = False,
) -> tuple[bool, str]:
    """Stop stack unless manual/other leases block (unless force). Returns (stopped, message)."""
    settings = ensure_runtime_dirs(settings)
    svc = Neo4jDockerService(settings)
    inst = svc.registry.get(stack)
    if not inst:
        raise RegistryError(f"Unknown instance: {stack}")

    inst = svc.refresh_status(inst)
    if inst.status != "running":
        return False, f"Stack {stack} already {inst.status}"

    if not force:
        if not stack_was_auto_started(settings, stack):
            audit(
                "ondemand.skip_stop",
                instance=stack,
                result="ok",
                detail={"reason": reason, "why": "not_auto_started"},
                settings=settings,
            )
            return False, "Not stopping: stack was not auto-started by a gateway"

        idle = idle_seconds if idle_seconds is not None else 60.0
        if any_lease_active_within(settings, stack, idle):
            audit(
                "ondemand.skip_stop",
                instance=stack,
                result="ok",
                detail={"reason": reason, "why": "lease_active"},
                settings=settings,
            )
            return False, "Not stopping: another gateway lease is active"

    try:
        svc.stop(stack)
    except (DockerUnavailableError, LifecycleError) as exc:
        audit(
            "ondemand.stop",
            instance=stack,
            result="error",
            detail={"reason": reason, "message": str(exc)[:500]},
            settings=settings,
        )
        raise

    audit(
        "ondemand.stop",
        instance=stack,
        result="ok",
        detail={"reason": reason, "idle_seconds": idle_seconds},
        settings=settings,
    )
    log.info("Stopped stack %s (reason=%s)", stack, reason)
    return True, f"Stopped {stack}"