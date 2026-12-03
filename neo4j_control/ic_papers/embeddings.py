"""OpenAI embedding API (optional when OPENAI_API_KEY set)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Iterable

from neo4j_control.ic_papers.settings import IcPapersSettings, load_ic_settings


class EmbeddingError(RuntimeError):
    pass


def embed_texts(
    texts: list[str],
    settings: IcPapersSettings | None = None,
) -> list[list[float]]:
    settings = settings or load_ic_settings()
    if not settings.openai_configured:
        raise EmbeddingError("OPENAI_API_KEY not configured")
    if not texts:
        return []
    payload = {
        "model": settings.embedding_model,
        "input": texts,
        "dimensions": settings.embedding_dimensions,
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        "https://api.openai.com/v1/embeddings",
        data=body,
        headers={
            "Authorization": f"Bearer {settings.openai_api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise EmbeddingError(f"OpenAI embeddings failed: {detail}") from exc
    except OSError as exc:
        raise EmbeddingError(str(exc)) from exc

    items = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
    return [item["embedding"] for item in items]


def embed_batch(texts: Iterable[str], settings: IcPapersSettings | None = None) -> list[list[float]]:
    return embed_texts(list(texts), settings)