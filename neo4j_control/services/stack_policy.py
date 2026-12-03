"""Per-stack MCP and backup policy (stack.control.json in each stack dir)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from neo4j_control.models import Neo4jInstance
from neo4j_control.stack_profiles import STACK_PROFILES, StackProfile

CONTROL_FILENAME = "stack.control.json"
DEFAULT_RETENTION_MIN = 10


@dataclass
class StackControl:
    mcp_write_enabled: bool = False
    database: str = "neo4j"
    backup_retention_min: int = DEFAULT_RETENTION_MIN

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> StackControl:
        return cls(
            mcp_write_enabled=bool(data.get("mcp_write_enabled", False)),
            database=str(data.get("database", "neo4j")),
            backup_retention_min=max(10, int(data.get("backup_retention_min", DEFAULT_RETENTION_MIN))),
        )


def control_path(instance: Neo4jInstance) -> Path:
    return Path(instance.compose_dir) / CONTROL_FILENAME


def load_stack_control(instance: Neo4jInstance) -> StackControl:
    path = control_path(instance)
    prof: StackProfile = STACK_PROFILES.get(instance.name, StackProfile())
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            ctrl = StackControl.from_dict(data)
            if "database" not in data:
                ctrl.database = prof.database
            return ctrl
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    return StackControl(
        mcp_write_enabled=not prof.read_only_default if instance.name in STACK_PROFILES else False,
        database=prof.database,
        backup_retention_min=DEFAULT_RETENTION_MIN,
    )


def save_stack_control(instance: Neo4jInstance, control: StackControl) -> Path:
    path = control_path(instance)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(control.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path


def write_enabled(instance: Neo4jInstance, *, cli_force_read_only: bool = False) -> bool:
    if cli_force_read_only:
        return False
    return load_stack_control(instance).mcp_write_enabled