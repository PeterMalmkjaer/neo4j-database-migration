"""Unit tests for .dump loader, version selection, Docker checks, and Desktop metadata."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from neo4j_control.config import (
    NEO4J_IMAGE_PRESETS,
    Settings,
    ensure_runtime_dirs,
    validate_neo4j_image,
)
from neo4j_control.logging_setup import setup_logging
from neo4j_control.services.bolt import BoltVerificationResult
from neo4j_control.services.desktop import _name_from_meta
from neo4j_control.services.docker_neo4j import (
    DockerUnavailableError,
    LifecycleError,
    Neo4jDockerService,
    docker_available,
)
from neo4j_control.services.dump_loader import (
    TINY_DUMP_BYTES,
    DumpLoadError,
    import_dump_to_stack,
    infer_db_name,
    inspect_dump,
    scan_dumps,
    stage_dump_for_neo4j_load,
    suggest_stack_name,
)


def _make_settings(root: Path) -> Settings:
    return ensure_runtime_dirs(
        Settings(
            project_root=root,
            data_dir=root / "data",
            logs_dir=root / "logs",
            stacks_dir=root / "data" / "stacks",
            dumps_dir=root / "dumps",
            registry_path=root / "data" / "instances.json",
            neo4j_image="neo4j:2025.11.2-community",
            default_password="test-password-123",
            bolt_port_base=17687,
            http_port_base=17474,
            streamlit_port=8517,
            streamlit_address="127.0.0.1",
        )
    )


def _write_fake_dump(path: Path, size: int = 32 * 1024, magic: bytes = b"DZV1\x28\xb5\x2f\xfd") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = magic + (b"\x00" * max(0, size - len(magic)))
    path.write_bytes(payload[:size])
    return path


class TestConfigAndValidation(unittest.TestCase):
    def test_presets_are_valid(self) -> None:
        self.assertGreaterEqual(len(NEO4J_IMAGE_PRESETS), 4)
        tags = [tag for tag, _ in NEO4J_IMAGE_PRESETS]
        self.assertIn("neo4j:2025.11.2-community", tags)
        self.assertIn("neo4j:2025.08.0-community", tags)
        self.assertIn("neo4j:5.26.0-community", tags)
        self.assertIn("neo4j:5.24.2-community", tags)
        for tag in tags:
            self.assertEqual(validate_neo4j_image(tag), tag)

    def test_validate_custom_image_rejects_bad_inputs(self) -> None:
        self.assertEqual(
            validate_neo4j_image("  neo4j:2025.11.2-community-ubi9  "),
            "neo4j:2025.11.2-community-ubi9",
        )
        for bad in ("", "neo4j:5.26\nFOO=bar", "neo4j:5.26; rm -rf /", "neo4j:5..26", "bad tag"):
            with self.assertRaises(ValueError):
                validate_neo4j_image(bad)


class TestDumpInspectionAndStaging(unittest.TestCase):
    def test_infer_and_suggest_names(self) -> None:
        self.assertEqual(infer_db_name("videnregnskaber-2026-10-20T15-39-40.dump"), "videnregnskaber")
        self.assertEqual(suggest_stack_name("videnregnskaber-2026-10-20T15-39-40.dump"), "videnregnskaber")
        self.assertEqual(suggest_stack_name("OM_Papers-2026-01-20.dump"), "om-papers")
        self.assertEqual(suggest_stack_name("123_test.dump"), "db-123-test")

    def test_scan_dumps_flags_tiny_and_sorts_real_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dumps_dir = root / "dumps"
            _write_fake_dump(dumps_dir / "neo4j-2026-10-20T15-40-17.dump", size=5298)
            _write_fake_dump(dumps_dir / "videnregnskaber-2026-10-20T15-39-40.dump", size=40 * 1024)
            (dumps_dir / "not-a-dump.txt").write_text("ignore", encoding="utf-8")

            found = scan_dumps(dumps_dir)
            self.assertEqual(len(found), 2)
            # Non-tiny dump should sort first
            self.assertEqual(found[0].filename, "videnregnskaber-2026-10-20T15-39-40.dump")
            self.assertFalse(found[0].is_tiny)
            self.assertTrue(found[0].magic_ok)
            self.assertIsNone(found[0].warning)

            self.assertEqual(found[1].filename, "neo4j-2026-10-20T15-40-17.dump")
            self.assertTrue(found[1].is_tiny)
            self.assertIn("Tiny dump", found[1].warning or "")

    def test_inspect_dump_warns_on_bad_magic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = _write_fake_dump(Path(tmp) / "weird.dump", size=30 * 1024, magic=b"NOPE")
            info = inspect_dump(bad)
            self.assertFalse(info.is_tiny)
            self.assertFalse(info.magic_ok)
            self.assertIn("Unrecognized archive header", info.warning or "")

    def test_stage_dump_maps_to_neo4j_dump_and_preserves_original(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            orig = _write_fake_dump(root / "videnregnskaber-2026-10-20T15-39-40.dump", size=25 * 1024)
            orig_bytes = orig.read_bytes()
            staging = root / ".load_staging"
            staged = stage_dump_for_neo4j_load(orig, staging)
            self.assertEqual(staged.name, "neo4j.dump")
            self.assertEqual(staged.read_bytes(), orig_bytes)
            self.assertTrue(orig.exists())


class TestDockerServiceAndDumpImport(unittest.TestCase):
    def test_docker_available_detects_stopped_daemon(self) -> None:
        compose_ok = subprocess.CompletedProcess(["docker", "compose", "version"], 0, "v5.1.4\n", "")
        info_fail = subprocess.CompletedProcess(
            ["docker", "info"], 1, "", "Cannot connect to the Docker daemon"
        )
        with mock.patch("neo4j_control.services.docker_neo4j.shutil.which", return_value="/usr/local/bin/docker"):
            with mock.patch(
                "neo4j_control.services.docker_neo4j.subprocess.run",
                side_effect=[compose_ok, info_fail],
            ):
                ok, detail = docker_available()
        self.assertFalse(ok)
        self.assertIn("Docker daemon is not running", detail)

    def test_create_with_custom_image_and_isolated_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            svc = Neo4jDockerService(settings)
            with mock.patch(
                "neo4j_control.services.docker_neo4j.docker_available",
                return_value=(False, "daemon stopped"),
            ):
                inst = svc.create(
                    "videnregnskaber",
                    image="neo4j:2025.08.0-community",
                    password="secret-password",
                    start=False,
                )
            self.assertEqual(inst.image, "neo4j:2025.08.0-community")
            stack_dir = Path(inst.compose_dir)
            env_text = (stack_dir / ".env").read_text(encoding="utf-8")
            self.assertIn("NEO4J_IMAGE=neo4j:2025.08.0-community", env_text)
            self.assertIn("COMPOSE_PROJECT_NAME=neo4j-videnregnskaber", env_text)
            compose_text = (stack_dir / "docker-compose.yml").read_text(encoding="utf-8")
            self.assertIn("neo4j_net:", compose_text)

    def test_import_refuses_tiny_dump_without_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            svc = Neo4jDockerService(settings)
            tiny = _write_fake_dump(settings.dumps_dir / "empty.dump", size=TINY_DUMP_BYTES - 1)
            with self.assertRaises(DumpLoadError) as ctx:
                import_dump_to_stack(svc, tiny, "empty-stack", image="neo4j:2025.11.2-community")
            self.assertIn("tiny dump", str(ctx.exception).lower())

    def test_import_requires_confirmation_to_overwrite_existing_stack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            svc = Neo4jDockerService(settings)
            with mock.patch(
                "neo4j_control.services.docker_neo4j.docker_available",
                return_value=(False, "daemon stopped"),
            ):
                svc.create("videnregnskaber", image="neo4j:2025.11.2-community")
            dump = _write_fake_dump(settings.dumps_dir / "videnregnskaber.dump", size=32 * 1024)
            with self.assertRaises(DumpLoadError) as ctx:
                import_dump_to_stack(
                    svc,
                    dump,
                    "videnregnskaber",
                    image="neo4j:2025.11.2-community",
                    overwrite=False,
                )
            self.assertIn("already exists", str(ctx.exception))

            # Even with overwrite=True, wrong typed confirmation must fail
            with self.assertRaises(DumpLoadError):
                import_dump_to_stack(
                    svc,
                    dump,
                    "videnregnskaber",
                    image="neo4j:2025.11.2-community",
                    overwrite=True,
                    confirm_overwrite_name="wrong-name",
                )

    def test_import_fails_fast_when_docker_stopped_without_deleting_existing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            svc = Neo4jDockerService(settings)
            with mock.patch(
                "neo4j_control.services.docker_neo4j.docker_available",
                return_value=(False, "Docker daemon is not running"),
            ):
                svc.create("videnregnskaber", image="neo4j:2025.11.2-community")
                dump = _write_fake_dump(settings.dumps_dir / "videnregnskaber.dump", size=32 * 1024)
                with mock.patch(
                    "neo4j_control.services.dump_loader.docker_available",
                    return_value=(False, "Docker daemon is not running"),
                ):
                    with self.assertRaises(DockerUnavailableError):
                        import_dump_to_stack(
                            svc,
                            dump,
                            "videnregnskaber",
                            image="neo4j:2025.11.2-community",
                            overwrite=True,
                            confirm_overwrite_name="videnregnskaber",
                        )
            # Existing stack must still be intact!
            self.assertIsNotNone(svc.registry.get("videnregnskaber"))

    def test_import_full_flow_loads_verifies_stops_and_audits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            setup_logging(settings)
            svc = Neo4jDockerService(settings)
            dump = _write_fake_dump(
                settings.dumps_dir / "videnregnskaber-2026-10-20T15-39-40.dump",
                size=64 * 1024,
            )

            compose_calls: list[tuple[str, ...]] = []

            def fake_run_compose(stack_dir: Path, *args: str, timeout: float = 180.0):
                compose_calls.append(args)
                if args and args[0] == "run":
                    # Confirm staged neo4j.dump exists while neo4j-admin runs
                    staged = stack_dir / ".load_staging" / "neo4j.dump"
                    self.assertTrue(staged.is_file(), "Staged neo4j.dump must exist during load")
                return subprocess.CompletedProcess(["docker", "compose", *args], 0, "Done\n", "")

            fake_verify = BoltVerificationResult(
                ok=True,
                message="Bolt OK — 1,234 nodes, 5,678 relationships",
                node_count=1234,
                relationship_count=5678,
                labels=["Document", "Metric"],
            )

            with (
                mock.patch(
                    "neo4j_control.services.docker_neo4j.docker_available",
                    return_value=(True, "Docker Compose v5 · Engine 28.0"),
                ),
                mock.patch(
                    "neo4j_control.services.dump_loader.docker_available",
                    return_value=(True, "Docker Compose v5 · Engine 28.0"),
                ),
                mock.patch(
                    "neo4j_control.services.docker_neo4j._run_compose",
                    side_effect=fake_run_compose,
                ),
                mock.patch(
                    "neo4j_control.services.dump_loader.run_compose",
                    side_effect=fake_run_compose,
                ),
                mock.patch(
                    "neo4j_control.services.docker_neo4j.bolt_ready",
                    return_value=(True, "Bolt ready"),
                ),
                mock.patch(
                    "neo4j_control.services.docker_neo4j.verify_database_counts",
                    return_value=fake_verify,
                ),
            ):
                res = import_dump_to_stack(
                    svc,
                    dump,
                    "videnregnskaber",
                    image="neo4j:2025.11.2-community",
                    verify_bolt=True,
                    stop_after_verify=True,
                )

            self.assertTrue(res.loaded)
            self.assertTrue(res.verified)
            self.assertTrue(res.stopped_after_verify)
            self.assertEqual(res.instance.status, "stopped")
            self.assertEqual(res.instance.node_count, 1234)
            self.assertEqual(res.instance.relationship_count, 5678)
            self.assertEqual(res.instance.source_dump, dump.name)

            # Staging dir must be cleaned up after load
            self.assertFalse((Path(res.instance.compose_dir) / ".load_staging").exists())

            # Check exact neo4j-admin database load command was invoked
            run_cmds = [c for c in compose_calls if c and c[0] == "run"]
            self.assertEqual(len(run_cmds), 1)
            self.assertIn("neo4j-admin", run_cmds[0])
            self.assertIn("database", run_cmds[0])
            self.assertIn("load", run_cmds[0])
            self.assertIn("neo4j", run_cmds[0])
            self.assertIn("--from-path=/dumps", run_cmds[0])
            self.assertIn("--overwrite-destination=true", run_cmds[0])

            # Check audit log recorded the full lifecycle
            audit_lines = [
                json.loads(line)
                for line in settings.audit_log_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            actions = [e["action"] for e in audit_lines]
            self.assertIn("dump.import.start", actions)
            self.assertIn("instance.create", actions)
            self.assertIn("dump.import.load", actions)
            self.assertIn("instance.verify_bolt", actions)
            self.assertIn("instance.stop", actions)
            self.assertIn("dump.import.complete", actions)

    def test_import_overwrite_with_confirmation_replaces_stack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            setup_logging(settings)
            svc = Neo4jDockerService(settings)
            dump = _write_fake_dump(settings.dumps_dir / "videnregnskaber.dump", size=32 * 1024)

            def fake_run_compose(stack_dir: Path, *args: str, timeout: float = 180.0):
                return subprocess.CompletedProcess(["docker", "compose", *args], 0, "ok\n", "")

            with (
                mock.patch(
                    "neo4j_control.services.docker_neo4j.docker_available",
                    return_value=(True, "ok"),
                ),
                mock.patch(
                    "neo4j_control.services.dump_loader.docker_available",
                    return_value=(True, "ok"),
                ),
                mock.patch(
                    "neo4j_control.services.docker_neo4j._run_compose",
                    side_effect=fake_run_compose,
                ),
                mock.patch(
                    "neo4j_control.services.dump_loader.run_compose",
                    side_effect=fake_run_compose,
                ),
            ):
                svc.create("videnregnskaber", image="neo4j:5.26.0-community")
                res = import_dump_to_stack(
                    svc,
                    dump,
                    "videnregnskaber",
                    image="neo4j:2025.11.2-community",
                    overwrite=True,
                    confirm_overwrite_name="videnregnskaber",
                    verify_bolt=False,
                )

            self.assertTrue(res.overwrote_existing)
            self.assertEqual(res.instance.image, "neo4j:2025.11.2-community")
            self.assertEqual(res.instance.status, "stopped")

    def test_create_rejects_short_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            svc = Neo4jDockerService(settings)
            with self.assertRaises(LifecycleError):
                svc.create("demo-db", password="short")


class TestDesktopMetadata(unittest.TestCase):
    def test_reads_name_from_relate_dbms_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dbms_dir = Path(tmp) / "dbms-d545d80a-18c8-4dd2-8f84-39b76898a02d"
            dbms_dir.mkdir()
            (dbms_dir / "relate.dbms.json").write_text(
                json.dumps({"name": "OM_Papers", "id": "d545d80a-18c8-4dd2-8f84-39b76898a02d"}),
                encoding="utf-8",
            )
            name, _ = _name_from_meta(dbms_dir, "d545d80a-18c8-4dd2-8f84-39b76898a02d")
            self.assertEqual(name, "OM_Papers")


if __name__ == "__main__":
    unittest.main()
