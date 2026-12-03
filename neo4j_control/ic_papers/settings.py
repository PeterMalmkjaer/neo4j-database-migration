"""Embedding and API keys for ic-papers (from project .env)."""

from __future__ import annotations

from dataclasses import dataclass

from neo4j_control.ic_papers.constants import DEFAULT_EMBED_DIM, DEFAULT_EMBED_MODEL
from neo4j_control.services.env_file import get_env_value


@dataclass(frozen=True)
class IcPapersSettings:
    openai_api_key: str
    embedding_model: str
    embedding_dimensions: int
    mathpix_app_id: str
    mathpix_app_key: str

    @property
    def openai_configured(self) -> bool:
        return bool(self.openai_api_key.strip())

    @property
    def mathpix_configured(self) -> bool:
        return bool(self.mathpix_app_id.strip() and self.mathpix_app_key.strip())


def load_ic_settings() -> IcPapersSettings:
    dim_raw = get_env_value("OPENAI_EMBEDDING_DIMENSIONS", str(DEFAULT_EMBED_DIM))
    try:
        dim = int(dim_raw)
    except ValueError:
        dim = DEFAULT_EMBED_DIM
    return IcPapersSettings(
        openai_api_key=get_env_value("OPENAI_API_KEY"),
        embedding_model=get_env_value("OPENAI_EMBEDDING_MODEL", DEFAULT_EMBED_MODEL),
        embedding_dimensions=dim,
        mathpix_app_id=get_env_value("MATHPIX_APP_ID"),
        mathpix_app_key=get_env_value("MATHPIX_APP_KEY"),
    )