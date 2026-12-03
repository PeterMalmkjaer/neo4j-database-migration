"""Tests for on-demand MCP gateway helpers (no Docker required)."""

from __future__ import annotations

import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from neo4j_control.config import Settings, ensure_runtime_dirs
from neo4j_control.ondemand.cli import main as cli_main
from neo4j_control.ondemand.gateway import GatewayApp
from neo4j_control.ondemand.leases import GatewayLease, read_leases, write_lease
from neo4j_control.ondemand.stacks import STACK_PROFILES, claude_config_snippet


def _settings(root: Path) -> Settings:
    return ensure_runtime_dirs(
        Settings(
            project_root=root,
            data_dir=root / "data",
            logs_dir=root / "logs",
            stacks_dir=root / "data" / "stacks",
            dumps_dir=root / "dumps",
            registry_path=root / "data" / "instances.json",
            neo4j_image="neo4j:2025.11.2-community",
            default_password="test-pass-12345",
            bolt_port_base=17687,
            http_port_base=17474,
            streamlit_port=8517,
            streamlit_address="127.0.0.1",
        )
    )


class OndemandUnitTests(unittest.TestCase):
    def test_claude_snippet_has_no_env_secrets(self) -> None:
        snippet = claude_config_snippet("om-papers", gateway_bin="/tmp/neo4j-ondemand")
        raw = json.dumps(snippet)
        self.assertNotIn("PASSWORD", raw)
        self.assertNotIn("--read-only", raw)
        snippet_ro = claude_config_snippet("x", gateway_bin="/tmp", mcp_write_enabled=False)
        self.assertIn("--read-only", json.dumps(snippet_ro))
        self.assertEqual(STACK_PROFILES["videnregnskaber"].database, "videnregnskaber")

    def test_read_only_blocks_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _settings(Path(tmp))
            lease = GatewayLease(pid=99999, stack="x", started_at="t", last_used="t")
            app = GatewayApp(
                stack="x",
                read_only=True,
                idle_seconds=60,
                settings=settings,
                lease=lease,
            )

            async def _run() -> str:
                import asyncio

                from mcp.server.context import ServerRequestContext

                ctx = mock.MagicMock(spec=ServerRequestContext)
                ctx.session = mock.AsyncMock()
                result = await app.forward_tool("write-cypher", {"query": "CREATE ()"}, ctx)
                return result.content[0].text if result.content else ""

            text = __import__("asyncio").run(_run())
            self.assertIn("read-only", text.lower())

    def test_lease_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _settings(Path(tmp))
            lease = GatewayLease(pid=42, stack="demo", started_at="2026-01-01T00:00:00+00:00")
            write_lease(settings, lease)
            loaded = read_leases(settings, "demo")
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].pid, 42)

    def test_harden_env_permissions(self) -> None:
        from neo4j_control.ondemand.cli import _harden_stack_env_files

        with tempfile.TemporaryDirectory() as tmp:
            settings = _settings(Path(tmp))
            stack = settings.stacks_dir / "demo"
            stack.mkdir(parents=True)
            env = stack / ".env"
            env.write_text("NEO4J_AUTH=neo4j/secret\n", encoding="utf-8")
            env.chmod(0o644)
            changed = _harden_stack_env_files(settings)
            self.assertIn(str(env), changed)
            self.assertEqual(env.stat().st_mode & 0o777, stat.S_IRUSR | stat.S_IWUSR)


if __name__ == "__main__":
    unittest.main()