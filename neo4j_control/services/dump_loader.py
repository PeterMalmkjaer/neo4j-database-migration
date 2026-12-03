"""Load Neo4j .dump archives into isolated local Docker Compose stacks.

Neo4j Community Edition hosts a single user database named ``neo4j`` per
isolated container. To load a dump file with any filename (such as
``videnregnskaber-2026-10-20T15-39-40.dump``) safely on both Neo4j 5.x and
2025.x, the archive is staged as a world-readable copy named ``neo4j.dump`` in
a temporary directory mounted read-only at ``/dumps``, then loaded with:

    neo4j-admin database load neo4j --from-path=/dumps --overwrite-destination=true
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from neo4j_control.audit import audit
from neo4j_control.config import (
    NEO4J_IMAGE_PRESETS,
    ensure_runtime_dirs,
    get_settings,
    validate_neo4j_image,
)
from neo4j_control.logging_setup import get_logger, setup_logging
from neo4j_control.models import Neo4jInstance
from neo4j_control.services.bolt import BoltVerificationResult
from neo4j_control.services.docker_neo4j import (
    DockerUnavailableError,
    LifecycleError,
    Neo4jDockerService,
    docker_available,
    run_compose,
)
from neo4j_control.services.registry import validate_name

log = get_logger("neo4j_control.dump_loader")

TINY_DUMP_BYTES = 20 * 1024  # 20 KB threshold for empty/Bloom-only dump warning

_NEO4J_DUMP_MAGICS = (
    b"DZV1",  # Neo4j 5.x / 2025.x ZSTD dump archive (DumpFormatV1)
    b"\x1f\x8b",  # Legacy gzip dump archive
)
_NEO4J_BACKUP_MAGICS = (
    b"BZV2",  # Neo4j full backup artifact (Aura / backup command)
)
_TS_SUFFIX_RE = re.compile(r"-\d{4}-\d{2}-\d{2}(?:[T_]\d{2}-\d{2}-\d{2})?$")
_NON_SLUG_RE = re.compile(r"[^a-z0-9-]+")


class DumpLoadError(RuntimeError):
    pass


@dataclass(frozen=True)
class DumpInfo:
    path: Path
    filename: str
    size_bytes: int
    modified_at: str
    is_tiny: bool
    magic_ok: bool
    inferred_db_name: str
    suggested_stack_name: str
    archive_kind: str  # "dump" | "backup" | "unknown"
    warning: str | None = None

    @property
    def size_human(self) -> str:
        size = float(self.size_bytes)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024.0 or unit == "GB":
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024.0
        return f"{self.size_bytes} B"


@dataclass
class DumpImportResult:
    instance: Neo4jInstance
    dump_filename: str
    dump_size_bytes: int
    overwrote_existing: bool
    loaded: bool
    verified: bool
    stopped_after_verify: bool
    verification: BoltVerificationResult | None = None
    steps: list[str] = field(default_factory=list)


def infer_db_name(filename: str) -> str:
    stem = Path(filename).name
    lower = stem.lower()
    if lower.endswith(".dump"):
        stem = stem[:-5]
    elif lower.endswith(".backup"):
        stem = stem[:-7]
    stripped = _TS_SUFFIX_RE.sub("", stem)
    return stripped or stem or "neo4j"


def suggest_stack_name(filename: str) -> str:
    raw = infer_db_name(filename).lower().replace("_", "-").replace(" ", "-")
    slug = _NON_SLUG_RE.sub("-", raw).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    if not slug or not slug[0].isalpha():
        slug = f"db-{slug}" if slug else "neo4j-db"
    slug = slug[:48].rstrip("-")
    if len(slug) < 2:
        slug = f"{slug}-db"
    return slug


def _read_archive_header(path: Path) -> bytes:
    try:
        with path.open("rb") as fh:
            return fh.read(4)
    except OSError:
        return b""


def _archive_kind(path: Path) -> str:
    header = _read_archive_header(path)
    if any(header.startswith(magic) for magic in _NEO4J_DUMP_MAGICS):
        return "dump"
    if any(header.startswith(magic) for magic in _NEO4J_BACKUP_MAGICS):
        return "backup"
    return "unknown"


def _has_valid_archive_magic(path: Path) -> bool:
    return _archive_kind(path) != "unknown"


_has_valid_dump_magic = _has_valid_archive_magic


def inspect_dump(path: Path) -> DumpInfo:
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise DumpLoadError(f"Dump file not found: {path}")
    stat = path.stat()
    size = stat.st_size
    modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    is_tiny = size < TINY_DUMP_BYTES
    kind = _archive_kind(path)
    magic_ok = kind != "unknown"
    inferred = infer_db_name(path.name)
    suggested = suggest_stack_name(path.name)

    warnings: list[str] = []
    if is_tiny:
        warnings.append(
            f"Tiny dump ({size:,} B < {TINY_DUMP_BYTES // 1024} KB): "
            "likely an empty database or Bloom metadata only."
        )
    if not magic_ok:
        warnings.append(
            "Unrecognized archive header (expected Neo4j DZV1 dump, gzip dump, or BZV2 backup)."
        )
    return DumpInfo(
        path=path,
        filename=path.name,
        size_bytes=size,
        modified_at=modified,
        is_tiny=is_tiny,
        magic_ok=magic_ok,
        inferred_db_name=inferred,
        suggested_stack_name=suggested,
        archive_kind=kind,
        warning=" ".join(warnings) if warnings else None,
    )


def scan_dumps(dumps_dir: Path) -> list[DumpInfo]:
    """Return all .dump files in dumps_dir, non-tiny dumps first then newest first."""
    if not dumps_dir.is_dir():
        return []
    found: list[DumpInfo] = []
    for child in sorted(dumps_dir.iterdir()):
        suffix = child.suffix.lower()
        if not child.is_file() or suffix not in (".dump", ".backup"):
            continue
        try:
            found.append(inspect_dump(child))
        except (DumpLoadError, OSError):
            continue
    found.sort(key=lambda d: (d.is_tiny, -d.size_bytes, d.filename))
    return found


def stage_dump_for_neo4j_load(dump_path: Path, staging_dir: Path) -> Path:
    """Copy dump_path into staging_dir/neo4j.dump with container-readable perms.

    Leaves the original dump file completely untouched and maps any filename to
    ``neo4j.dump`` so ``neo4j-admin database load neo4j --from-path=/dumps``
    works identically on Neo4j 5.x and 2025.x Community containers.
    """
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_dir, 0o755)
    kind = _archive_kind(dump_path)
    target_name = "neo4j.backup" if kind == "backup" else "neo4j.dump"
    target = staging_dir / target_name
    shutil.copy2(dump_path, target)
    os.chmod(target, 0o644)
    return target


def import_dump_to_stack(
    svc: Neo4jDockerService,
    dump_path: Path,
    stack_name: str,
    *,
    image: str | None = None,
    password: str | None = None,
    overwrite: bool = False,
    confirm_overwrite_name: str = "",
    allow_tiny: bool = False,
    verify_bolt: bool = True,
    stop_after_verify: bool = True,
    on_step: Callable[[str], None] | None = None,
) -> DumpImportResult:
    """Create an isolated Docker Neo4j stack and load a .dump into its 'neo4j' DB."""
    steps: list[str] = []

    def _step(msg: str) -> None:
        steps.append(msg)
        log.info("[%s] %s", stack_name, msg)
        if on_step:
            on_step(msg)

    info = inspect_dump(dump_path)
    stack_name = validate_name(stack_name)
    try:
        resolved_image = validate_neo4j_image(image or svc.settings.neo4j_image)
    except ValueError as exc:
        raise DumpLoadError(str(exc)) from exc

    if info.is_tiny and not allow_tiny:
        raise DumpLoadError(
            f"Refusing to load tiny dump '{info.filename}' ({info.size_bytes:,} B < "
            f"{TINY_DUMP_BYTES // 1024} KB) without explicit confirmation."
        )

    existing_reg = svc.registry.get(stack_name)
    stack_dir = svc.settings.stacks_dir / stack_name
    exists = existing_reg is not None or stack_dir.exists()
    if exists:
        if not overwrite or confirm_overwrite_name.strip() != stack_name:
            raise DumpLoadError(
                f"Stack '{stack_name}' already exists. Overwriting requires explicit "
                f"confirmation (overwrite=True and typing '{stack_name}')."
            )
        if (
            existing_reg is not None
            and (existing_reg.node_count or 0) > 0
        ):
            raise DumpLoadError(
                f"Refusing to overwrite stack '{stack_name}' that already has "
                f"{existing_reg.node_count:,} nodes loaded (use a new stack name)."
            )

    ok, detail = docker_available()
    if not ok:
        audit(
            "dump.import.blocked",
            instance=stack_name,
            result="error",
            detail={"reason": detail, "dump": info.filename},
            settings=svc.settings,
        )
        raise DockerUnavailableError(
            f"Cannot load dump '{info.filename}' into '{stack_name}': {detail}"
        )

    audit(
        "dump.import.start",
        instance=stack_name,
        result="ok",
        detail={
            "dump": info.filename,
            "size_bytes": info.size_bytes,
            "image": resolved_image,
            "overwrite": exists,
            "is_tiny": info.is_tiny,
        },
        settings=svc.settings,
    )

    overwrote_existing = False
    if exists:
        _step(f"Removing existing stack '{stack_name}' (confirmed overwrite)")
        if existing_reg is not None:
            svc.delete(stack_name, confirm_name=stack_name, remove_volumes=True)
        elif stack_dir.exists():
            shutil.rmtree(stack_dir)
        overwrote_existing = True
        audit(
            "dump.import.overwrite_teardown",
            instance=stack_name,
            result="ok",
            detail={"dump": info.filename},
            settings=svc.settings,
        )

    _step(f"Creating isolated stack '{stack_name}' with image {resolved_image}")
    inst = svc.create(
        stack_name,
        password=password,
        image=resolved_image,
        start=False,
    )
    stack_dir = Path(inst.compose_dir)
    staging_dir = stack_dir / ".load_staging"

    try:
        staged = stage_dump_for_neo4j_load(info.path, staging_dir)
        _step(
            f"Staging '{info.filename}' ({info.size_human}, {info.archive_kind}) "
            f"as /dumps/{staged.name}"
        )

        _step("Running neo4j-admin database load neo4j --from-path=/dumps --overwrite-destination=true")
        proc = run_compose(
            stack_dir,
            "run",
            "--rm",
            "--no-deps",
            "--entrypoint",
            "neo4j-admin",
            "-v",
            f"{staging_dir.resolve()}:/dumps:ro",
            "neo4j",
            "database",
            "load",
            "neo4j",
            "--from-path=/dumps",
            "--overwrite-destination=true",
            timeout=600.0,
        )
        if proc.returncode != 0:
            err_text = (proc.stderr or proc.stdout or "neo4j-admin database load failed").strip()
            inst.status = "error"
            inst.last_error = err_text[:2000]
            svc.registry.update(inst)
            audit(
                "dump.import.load",
                instance=stack_name,
                result="error",
                detail={
                    "dump": info.filename,
                    "image": resolved_image,
                    "returncode": proc.returncode,
                    "stderr": err_text[:2000],
                },
                settings=svc.settings,
            )
            raise DumpLoadError(f"neo4j-admin database load failed (rc={proc.returncode}): {err_text}")

        inst.source_dump = info.filename
        inst.status = "stopped"
        inst.last_error = None
        svc.registry.update(inst)
        audit(
            "dump.import.load",
            instance=stack_name,
            result="ok",
            detail={
                "dump": info.filename,
                "size_bytes": info.size_bytes,
                "image": resolved_image,
            },
            settings=svc.settings,
        )
        _step("Dump loaded into isolated Docker volume")
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

    verification: BoltVerificationResult | None = None
    verified = False
    stopped_after = False

    if verify_bolt:
        _step(f"Starting '{stack_name}' briefly to verify Bolt at {inst.bolt_uri}")
        inst = svc.start(stack_name, wait_bolt=True)
        verification = svc.verify_bolt(stack_name, timeout_s=90.0)
        verified = verification.ok
        inst = svc.registry.get(stack_name) or inst
        if not verification.ok:
            audit(
                "dump.import.verify",
                instance=stack_name,
                result="error",
                detail={"message": verification.message[:500]},
                settings=svc.settings,
            )
            if stop_after_verify:
                try:
                    svc.stop(stack_name)
                    stopped_after = True
                except (DockerUnavailableError, LifecycleError):
                    pass
            raise DumpLoadError(
                f"Dump loaded into '{stack_name}', but Bolt verification failed: "
                f"{verification.message}"
            )
        _step(verification.message)
        if stop_after_verify:
            _step(f"Stopping '{stack_name}' (on-demand mode)")
            inst = svc.stop(stack_name)
            stopped_after = True

    audit(
        "dump.import.complete",
        instance=stack_name,
        result="ok",
        detail={
            "dump": info.filename,
            "size_bytes": info.size_bytes,
            "image": resolved_image,
            "bolt_uri": inst.bolt_uri,
            "http_uri": inst.http_uri,
            "verified": verified,
            "node_count": verification.node_count if verification else None,
            "relationship_count": verification.relationship_count if verification else None,
            "stopped_after_verify": stopped_after,
        },
        settings=svc.settings,
    )
    return DumpImportResult(
        instance=inst,
        dump_filename=info.filename,
        dump_size_bytes=info.size_bytes,
        overwrote_existing=overwrote_existing,
        loaded=True,
        verified=verified,
        stopped_after_verify=stopped_after,
        verification=verification,
        steps=steps,
    )


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import a Neo4j .dump file into an isolated local Docker stack."
    )
    parser.add_argument("--dump", required=True, help="Path to the .dump file.")
    parser.add_argument("--name", help="Target stack name (default: inferred from filename).")
    parser.add_argument(
        "--image",
        default=NEO4J_IMAGE_PRESETS[0][0],
        help=f"Neo4j Docker image tag (default: {NEO4J_IMAGE_PRESETS[0][0]}).",
    )
    parser.add_argument("--password", default=None, help="Neo4j password (min 8 chars).")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting an existing stack of the same name.",
    )
    parser.add_argument(
        "--allow-tiny",
        action="store_true",
        help="Allow loading dumps smaller than 20 KB.",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip starting the container for Bolt node/relationship count verification.",
    )
    parser.add_argument(
        "--keep-running",
        action="store_true",
        help="Leave the container running after verification instead of stopping it.",
    )
    args = parser.parse_args(argv)

    settings = ensure_runtime_dirs(get_settings())
    setup_logging(settings)
    svc = Neo4jDockerService(settings)

    dump_path = Path(args.dump)
    stack_name = args.name or suggest_stack_name(dump_path.name)

    try:
        res = import_dump_to_stack(
            svc,
            dump_path,
            stack_name,
            image=args.image,
            password=args.password,
            overwrite=args.overwrite,
            confirm_overwrite_name=stack_name if args.overwrite else "",
            allow_tiny=args.allow_tiny,
            verify_bolt=not args.no_verify,
            stop_after_verify=not args.keep_running,
            on_step=lambda msg: print(f"  -> {msg}"),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: stack={res.instance.name} image={res.instance.image} "
        f"bolt={res.instance.bolt_uri} http={res.instance.http_uri} "
        f"status={res.instance.status}"
    )
    if res.verification:
        print(f"    {res.verification.message} labels={res.verification.labels}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
