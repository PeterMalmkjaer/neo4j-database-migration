"""Offline stack backups to backups/<stack>/<timestamp>.dump (stop → dump → start)."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from neo4j_control.audit import audit
from neo4j_control.config import Settings, ensure_runtime_dirs
from neo4j_control.logging_setup import get_logger
from neo4j_control.services.docker_neo4j import (
    DockerUnavailableError,
    LifecycleError,
    Neo4jDockerService,
    docker_available,
    run_compose,
)
from neo4j_control.services.dump_loader import import_dump_to_stack
from neo4j_control.services.registry import RegistryError
from neo4j_control.services.stack_policy import load_stack_control

log = get_logger("neo4j_control.backup")


class BackupError(RuntimeError):
    pass


@dataclass(frozen=True)
class BackupRecord:
    stack: str
    path: str
    filename: str
    size_bytes: int
    sha256: str
    created_at: str
    database: str
    reason: str


def backups_root(settings: Settings | None = None) -> Path:
    settings = ensure_runtime_dirs(settings)
    root = settings.project_root / "backups"
    root.mkdir(parents=True, exist_ok=True)
    return root


def stack_backup_dir(settings: Settings | None, stack: str) -> Path:
    path = backups_root(settings) / stack
    path.mkdir(parents=True, exist_ok=True)
    return path


def _timestamp_slug() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _append_manifest(stack_dir: Path, record: BackupRecord) -> None:
    manifest = stack_dir / "manifest.jsonl"
    line = json.dumps(asdict(record), ensure_ascii=False) + "\n"
    with manifest.open("a", encoding="utf-8") as fh:
        fh.write(line)


def list_backups(settings: Settings | None, stack: str) -> list[BackupRecord]:
    directory = stack_backup_dir(settings, stack)
    manifest = directory / "manifest.jsonl"
    if manifest.is_file():
        records: list[BackupRecord] = []
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                records.append(BackupRecord(**data))
            except (json.JSONDecodeError, TypeError):
                continue
        records.sort(key=lambda r: r.created_at, reverse=True)
        return records
    out: list[BackupRecord] = []
    for path in sorted(directory.glob("*.dump"), reverse=True):
        if not path.is_file():
            continue
        try:
            st = path.stat()
            sha_path = path.with_suffix(path.suffix + ".sha256")
            sha = sha_path.read_text(encoding="utf-8").strip() if sha_path.is_file() else ""
            out.append(
                BackupRecord(
                    stack=stack,
                    path=str(path),
                    filename=path.name,
                    size_bytes=st.st_size,
                    sha256=sha,
                    created_at=datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                    database="neo4j",
                    reason="legacy",
                )
            )
        except OSError:
            continue
    return out


def enforce_retention(settings: Settings | None, stack: str) -> list[str]:
    svc = Neo4jDockerService(settings)
    inst = svc.registry.get(stack)
    if not inst:
        raise RegistryError(f"Unknown instance: {stack}")
    keep = load_stack_control(inst).backup_retention_min
    records = list_backups(settings, stack)
    removed: list[str] = []
    for extra in records[keep:]:
        path = Path(extra.path)
        path.unlink(missing_ok=True)
        path.with_suffix(path.suffix + ".sha256").unlink(missing_ok=True)
        removed.append(extra.filename)
    if removed:
        audit(
            "backup.retention",
            instance=stack,
            result="ok",
            detail={"removed": removed, "keep": keep},
            settings=svc.settings,
        )
    return removed


def create_offline_backup(
    stack: str,
    *,
    reason: str = "manual",
    trigger: str = "cli",
    return_running: bool = True,
    settings: Settings | None = None,
) -> BackupRecord:
    """Stop stack (if needed), neo4j-admin offline dump, optional restart, sha256 + audit."""
    svc = Neo4jDockerService(settings)
    inst = svc.registry.get(stack)
    if not inst:
        raise RegistryError(f"Unknown instance: {stack}")

    ok, detail = docker_available()
    if not ok:
        raise DockerUnavailableError(detail)

    ctrl = load_stack_control(inst)
    database = ctrl.database
    stack_dir = Path(inst.compose_dir)
    inst = svc.refresh_status(inst)
    was_running = inst.status == "running"

    if was_running:
        log.info("Stopping %s for offline backup", stack)
        inst = svc.stop(stack)

    staging = stack_dir / ".backup_staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)

    try:
        proc = run_compose(
            stack_dir,
            "run",
            "--rm",
            "--no-deps",
            "--entrypoint",
            "neo4j-admin",
            "-v",
            f"{staging.resolve()}:/backups",
            "neo4j",
            "database",
            "dump",
            database,
            f"--to-path=/backups",
            timeout=900.0,
        )
        if proc.returncode != 0:
            msg = (proc.stderr or proc.stdout or "neo4j-admin database dump failed").strip()
            audit(
                "backup.create",
                instance=stack,
                result="error",
                detail={"reason": reason, "trigger": trigger, "message": msg[:500]},
                settings=svc.settings,
            )
            raise BackupError(msg)

        candidates = list(staging.glob("*.dump")) + list(staging.glob(f"{database}.dump"))
        if not candidates:
            candidates = list(staging.iterdir())
        if not candidates:
            raise BackupError("Dump produced no output file")
        staged = candidates[0]
        dest_dir = stack_backup_dir(svc.settings, stack)
        filename = f"{_timestamp_slug()}.dump"
        dest = dest_dir / filename
        shutil.copy2(staged, dest)
        digest = _sha256_file(dest)
        dest.with_suffix(dest.suffix + ".sha256").write_text(digest + "\n", encoding="utf-8")

        record = BackupRecord(
            stack=stack,
            path=str(dest),
            filename=filename,
            size_bytes=dest.stat().st_size,
            sha256=digest,
            created_at=datetime.now(timezone.utc).isoformat(),
            database=database,
            reason=reason,
        )
        _append_manifest(dest_dir, record)
        enforce_retention(svc.settings, stack)
        audit(
            "backup.create",
            instance=stack,
            result="ok",
            detail={
                "reason": reason,
                "trigger": trigger,
                "sha256": digest,
                "size_bytes": record.size_bytes,
                "filename": filename,
                "database": database,
            },
            settings=svc.settings,
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    if return_running or was_running:
        svc.start(stack, wait_bolt=True)

    return record


def restore_stack_from_backup(
    stack: str,
    backup_path: Path,
    *,
    confirm_name: str,
    settings: Settings | None = None,
) -> None:
    if confirm_name.strip() != stack:
        raise BackupError("Typed confirmation does not match stack name.")
    svc = Neo4jDockerService(settings)
    path = Path(backup_path).resolve()
    if not path.is_file():
        raise BackupError(f"Backup not found: {path}")

    create_offline_backup(
        stack,
        reason="pre_restore",
        trigger="restore",
        return_running=False,
        settings=svc.settings,
    )

    import_dump_to_stack(
        svc,
        path,
        stack,
        overwrite=True,
        confirm_overwrite_name=stack,
        verify_bolt=True,
        stop_after_verify=False,
    )
    audit(
        "backup.restore",
        instance=stack,
        result="ok",
        detail={"from": path.name, "sha256": _sha256_file(path)},
        settings=svc.settings,
    )