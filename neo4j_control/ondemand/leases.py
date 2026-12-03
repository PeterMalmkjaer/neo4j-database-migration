"""Per-stack gateway leases (PID + last activity) and cross-process start locks."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from neo4j_control.config import Settings, ensure_runtime_dirs

_LOCK_SUFFIX = ".start.lock"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class GatewayLease:
    pid: int
    stack: str
    started_at: str
    last_used: str = ""
    auto_started: bool = False

    def __post_init__(self) -> None:
        if not self.last_used:
            self.last_used = self.started_at

    def touch(self) -> None:
        self.last_used = _now_iso()

    @classmethod
    def from_dict(cls, data: dict) -> GatewayLease:
        return cls(
            pid=int(data["pid"]),
            stack=str(data["stack"]),
            started_at=str(data["started_at"]),
            last_used=str(data.get("last_used", data["started_at"])),
            auto_started=bool(data.get("auto_started", False)),
        )


def runtime_root(settings: Settings | None = None) -> Path:
    settings = ensure_runtime_dirs(settings)
    root = settings.data_dir / "runtime" / "ondemand"
    root.mkdir(parents=True, exist_ok=True)
    return root


def stack_dir(settings: Settings | None, stack: str) -> Path:
    path = runtime_root(settings) / stack
    path.mkdir(parents=True, exist_ok=True)
    return path


def lease_path(settings: Settings | None, stack: str, pid: int) -> Path:
    return stack_dir(settings, stack) / f"{pid}.json"


def write_lease(settings: Settings | None, lease: GatewayLease) -> None:
    path = lease_path(settings, lease.stack, lease.pid)
    path.write_text(json.dumps(asdict(lease), indent=2) + "\n", encoding="utf-8")


def remove_lease(settings: Settings | None, stack: str, pid: int) -> None:
    lease_path(settings, stack, pid).unlink(missing_ok=True)


def read_leases(settings: Settings | None, stack: str) -> list[GatewayLease]:
    directory = stack_dir(settings, stack)
    out: list[GatewayLease] = []
    for path in directory.glob("*.json"):
        if path.name.endswith(_LOCK_SUFFIX):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            out.append(GatewayLease.from_dict(data))
        except (OSError, json.JSONDecodeError, KeyError, ValueError):
            continue
    return out


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def prune_dead_leases(settings: Settings | None, stack: str) -> None:
    for lease in read_leases(settings, stack):
        if not pid_alive(lease.pid):
            remove_lease(settings, stack, lease.pid)


def any_lease_active_within(
    settings: Settings | None, stack: str, idle_seconds: float
) -> bool:
    prune_dead_leases(settings, stack)
    now = time.time()
    for lease in read_leases(settings, stack):
        if not pid_alive(lease.pid):
            continue
        try:
            last = datetime.fromisoformat(lease.last_used.replace("Z", "+00:00")).timestamp()
        except ValueError:
            last = now
        if last >= now - idle_seconds:
            return True
    return False


def stack_was_auto_started(settings: Settings | None, stack: str) -> bool:
    for lease in read_leases(settings, stack):
        if pid_alive(lease.pid) and lease.auto_started:
            return True
    return False


def mark_auto_started(settings: Settings | None, stack: str, pid: int) -> None:
    for lease in read_leases(settings, stack):
        if lease.pid == pid:
            lease.auto_started = True
            write_lease(settings, lease)
            return


class StartLock:
    """Advisory flock lock for docker compose up per stack."""

    def __init__(self, settings: Settings | None, stack: str) -> None:
        self.path = stack_dir(settings, stack) / _LOCK_SUFFIX
        self._fh = None

    def __enter__(self) -> StartLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a", encoding="utf-8")
        try:
            import fcntl

            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass
        return self

    def __exit__(self, *args: object) -> None:
        if self._fh is None:
            return
        try:
            import fcntl

            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except ImportError:
            pass
        self._fh.close()
        self._fh = None