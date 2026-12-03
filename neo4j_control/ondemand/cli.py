"""CLI: status | ensure-running | stop | harden-env (no secrets on stdout)."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from neo4j_control.config import ensure_runtime_dirs, get_settings
from neo4j_control.ondemand.lifecycle import ensure_running, status_snapshot, stop_stack
from neo4j_control.services.backup import BackupError, create_offline_backup
from neo4j_control.services.registry import RegistryError

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2


def _harden_stack_env_files(settings=None) -> list[str]:
    settings = ensure_runtime_dirs(settings or get_settings())
    changed: list[str] = []
    for stack_dir in settings.stacks_dir.iterdir():
        if not stack_dir.is_dir():
            continue
        env_path = stack_dir / ".env"
        if not env_path.is_file():
            continue
        mode = env_path.stat().st_mode
        if mode & (stat.S_IRGRP | stat.S_IROTH | stat.S_IWGRP | stat.S_IWOTH):
            os.chmod(env_path, stat.S_IRUSR | stat.S_IWUSR)
            changed.append(str(env_path))
    return changed


def _cmd_status(stack: str) -> int:
    try:
        snap = status_snapshot(stack)
    except RegistryError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return EXIT_ERROR
    print(
        json.dumps(
            {
                "ok": True,
                "name": snap.name,
                "status": snap.status,
                "bolt_uri": snap.bolt_uri,
                "bolt_port": snap.bolt_port,
                "running": snap.running,
                "message": snap.message,
            }
        )
    )
    return EXIT_OK


def _cmd_ensure(stack: str, wait_bolt: float) -> int:
    try:
        inst = ensure_running(stack, wait_bolt=bool(wait_bolt), trigger="cli")
    except Exception as exc:  # noqa: BLE001 — CLI boundary
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return EXIT_ERROR
    print(
        json.dumps(
            {
                "ok": True,
                "name": inst.name,
                "status": inst.status,
                "bolt_uri": inst.bolt_uri,
            }
        )
    )
    return EXIT_OK


def _cmd_stop(stack: str, force: bool) -> int:
    try:
        stopped, message = stop_stack(stack, reason="cli", force=force)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps({"ok": True, "stopped": stopped, "message": message}))
    return EXIT_OK


def _cmd_harden_env() -> int:
    changed = _harden_stack_env_files()
    print(json.dumps({"ok": True, "chmod_600": changed}))
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="neo4j-control-cli", description="Neo4j stack ops")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="JSON status for a stack")
    p_status.add_argument("stack")

    p_ensure = sub.add_parser("ensure-running", help="Start stack and wait for Bolt")
    p_ensure.add_argument("stack")
    p_ensure.add_argument("--wait-bolt", type=float, default=90.0)

    p_stop = sub.add_parser("stop", help="Stop stack (respects gateway leases unless --force)")
    p_stop.add_argument("stack")
    p_stop.add_argument("--force", action="store_true")

    sub.add_parser("harden-env", help="chmod 600 all stack .env files")

    p_backup = sub.add_parser("backup", help="Offline dump to backups/<stack>/")
    p_backup.add_argument("stack")

    args = parser.parse_args(argv)
    if args.command == "status":
        return _cmd_status(args.stack)
    if args.command == "ensure-running":
        return _cmd_ensure(args.stack, args.wait_bolt)
    if args.command == "stop":
        return _cmd_stop(args.stack, args.force)
    if args.command == "harden-env":
        return _cmd_harden_env()
    if args.command == "backup":
        try:
            record = create_offline_backup(args.stack, reason="cli", trigger="neo4j_control.cli")
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
            return EXIT_ERROR
        print(
            json.dumps(
                {
                    "ok": True,
                    "path": record.path,
                    "sha256": record.sha256,
                    "size_bytes": record.size_bytes,
                }
            )
        )
        return EXIT_OK
    return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())