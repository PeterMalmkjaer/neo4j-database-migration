"""Application configuration loaded from environment / .env."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Project root = parent of the neo4j_control package
PROJECT_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(PROJECT_ROOT / ".env")

# Verified against Docker Hub library/neo4j (amd64 + arm64 community images).
# Note: neo4j:5.24.0 does not exist on Docker Hub (404); 5.24.2-community is the
# matching 5.24 patch tag (same block-block-1.1 store format as Desktop 5.24.0).
NEO4J_IMAGE_PRESETS: tuple[tuple[str, str], ...] = (
    ("neo4j:2025.11.2-community", "2025.11.2 Community (empty/fresh DBs only)"),
    ("neo4j:2026.10.2-enterprise", "2026.10.2 Enterprise (Aura full backups; license eval/dev)"),
    ("neo4j:2025.11.2-enterprise", "2025.11.2 Enterprise (loads Desktop block dumps; license eval/dev)"),
    ("neo4j:2025.08.0-community", "2025.08.0 Community (empty/fresh DBs only)"),
    ("neo4j:2025.08.0-enterprise", "2025.08.0 Enterprise (loads Desktop/Aura dumps; license eval/dev)"),
    ("neo4j:5.26.0-community", "5.26.0 Community (5.26 LTS)"),
    ("neo4j:5.24.2-community", "5.24.2 Community (matches Desktop 5.24.0; 5.24.0 not on Hub)"),
)

_IMAGE_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/@-]{1,199}$")


def validate_neo4j_image(image: str) -> str:
    """Validate a Docker image reference so it is safe to write into stack .env."""
    cleaned = image.strip()
    if not cleaned or not _IMAGE_RE.match(cleaned) or ".." in cleaned:
        raise ValueError(
            "Invalid Docker image tag. Use a reference like 'neo4j:2025.11.2-community' "
            "(letters, digits, '.', '_', '-', '/', ':')."
        )
    return cleaned


def _path(env_key: str, default: str) -> Path:
    raw = os.getenv(env_key, default)
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


@dataclass(frozen=True)
class Settings:
    project_root: Path
    data_dir: Path
    logs_dir: Path
    stacks_dir: Path
    dumps_dir: Path
    registry_path: Path
    neo4j_image: str
    default_password: str
    bolt_port_base: int
    http_port_base: int
    streamlit_port: int
    streamlit_address: str

    @property
    def app_log_path(self) -> Path:
        return self.logs_dir / "app.log"

    @property
    def audit_log_path(self) -> Path:
        return self.logs_dir / "audit.log"


def get_settings() -> Settings:
    data_dir = _path("NEO4J_CONTROL_DATA_DIR", "data")
    logs_dir = _path("NEO4J_CONTROL_LOGS_DIR", "logs")
    stacks_dir = _path("NEO4J_CONTROL_STACKS_DIR", "data/stacks")
    dumps_dir = _path("NEO4J_CONTROL_DUMPS_DIR", "dumps")
    return Settings(
        project_root=PROJECT_ROOT,
        data_dir=data_dir,
        logs_dir=logs_dir,
        stacks_dir=stacks_dir,
        dumps_dir=dumps_dir,
        registry_path=data_dir / "instances.json",
        neo4j_image=os.getenv("NEO4J_IMAGE", "neo4j:2025.11.2-community"),
        default_password=os.getenv("NEO4J_DEFAULT_PASSWORD", "changeme-local-only"),
        bolt_port_base=int(os.getenv("NEO4J_BOLT_PORT_BASE", "7687")),
        http_port_base=int(os.getenv("NEO4J_HTTP_PORT_BASE", "7474")),
        streamlit_port=int(os.getenv("STREAMLIT_SERVER_PORT", "8517")),
        streamlit_address=os.getenv("STREAMLIT_SERVER_ADDRESS", "127.0.0.1"),
    )


def ensure_runtime_dirs(settings: Settings | None = None) -> Settings:
    settings = settings or get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    settings.stacks_dir.mkdir(parents=True, exist_ok=True)
    settings.dumps_dir.mkdir(parents=True, exist_ok=True)
    return settings
