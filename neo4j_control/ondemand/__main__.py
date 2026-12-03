"""Entry: python -m neo4j_control.ondemand  →  neo4j-ondemand gateway or backup."""

from __future__ import annotations

import json
import sys

from neo4j_control.ondemand.gateway import run_gateway_stdio


def backup_stack(argv: list[str]) -> int:
    if len(argv) < 1:
        print("usage: neo4j-ondemand backup <stack>", file=sys.stderr)
        return 2
    stack = argv[0]
    try:
        from neo4j_control.services.backup import BackupError, create_offline_backup

        record = create_offline_backup(stack, reason="cli", trigger="neo4j-ondemand")
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "ok": True,
                "stack": record.stack,
                "path": record.path,
                "sha256": record.sha256,
                "size_bytes": record.size_bytes,
            }
        )
    )
    return 0


def main() -> None:
    argv = sys.argv[1:]
    if argv and argv[0] == "backup":
        raise SystemExit(backup_stack(argv[1:]))
    run_gateway_stdio(argv)


if __name__ == "__main__":
    main()