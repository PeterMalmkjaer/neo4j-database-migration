"""Tests for stack policy and backup helpers."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from neo4j_control.models import Neo4jInstance
from neo4j_control.ondemand.stacks import claude_config_snippet
from neo4j_control.services.backup import enforce_retention, list_backups
from neo4j_control.services.stack_policy import (
    StackControl,
    load_stack_control,
    save_stack_control,
)


class BackupPolicyTests(unittest.TestCase):
    def test_claude_snippet_omits_read_only_when_write(self) -> None:
        block = claude_config_snippet("om-papers", gateway_bin="/x", mcp_write_enabled=True)
        args = block["om-papers"]["args"]
        self.assertNotIn("--read-only", args)

    def test_stack_control_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            inst = Neo4jInstance(
                name="demo",
                bolt_port=17687,
                http_port=17474,
                compose_dir=str(Path(tmp) / "demo"),
                image="neo4j:2025.11.2-community",
            )
            Path(inst.compose_dir).mkdir(parents=True)
            ctrl = StackControl(mcp_write_enabled=True, database="neo4j", backup_retention_min=12)
            save_stack_control(inst, ctrl)
            loaded = load_stack_control(inst)
            self.assertTrue(loaded.mcp_write_enabled)
            self.assertEqual(loaded.backup_retention_min, 12)

    def test_retention_never_below_10(self) -> None:
        ctrl = StackControl.from_dict({"backup_retention_min": 3})
        self.assertEqual(ctrl.backup_retention_min, 10)

    def test_enforce_retention(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            from neo4j_control.config import Settings, ensure_runtime_dirs

            settings = ensure_runtime_dirs(
                Settings(
                    project_root=Path(tmp),
                    data_dir=Path(tmp) / "data",
                    logs_dir=Path(tmp) / "logs",
                    stacks_dir=Path(tmp) / "data/stacks",
                    dumps_dir=Path(tmp) / "dumps",
                    registry_path=Path(tmp) / "data/instances.json",
                    neo4j_image="neo4j:2025.11.2-community",
                    default_password="test-pass-12345",
                    bolt_port_base=17687,
                    http_port_base=17474,
                    streamlit_port=8517,
                    streamlit_address="127.0.0.1",
                )
            )
            bdir = settings.project_root / "backups" / "demo"
            bdir.mkdir(parents=True)
            registry = settings.registry_path
            registry.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "instances": [
                            {
                                "name": "demo",
                                "bolt_port": 17687,
                                "http_port": 17474,
                                "compose_dir": str(settings.stacks_dir / "demo"),
                                "image": "neo4j:2025.11.2-community",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            inst = Neo4jInstance(
                name="demo",
                bolt_port=17687,
                http_port=17474,
                compose_dir=str(settings.stacks_dir / "demo"),
                image="neo4j:2025.11.2-community",
            )
            Path(inst.compose_dir).mkdir(parents=True)
            save_stack_control(inst, StackControl(backup_retention_min=10))
            for index in range(12):
                path = bdir / f"2026010{index}.dump"
                path.write_bytes(b"x" * 10)
                path.with_suffix(path.suffix + ".sha256").write_text(f"hash{index}\n")
            removed = enforce_retention(settings, "demo")
            self.assertEqual(len(removed), 2)
            self.assertEqual(len(list(bdir.glob("*.dump"))), 10)


if __name__ == "__main__":
    unittest.main()