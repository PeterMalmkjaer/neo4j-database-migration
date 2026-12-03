"""Unit tests for ic-papers parsing and chunking."""

from __future__ import annotations

import unittest
from pathlib import Path

from neo4j_control.ic_papers.chunking import chunk_text
from neo4j_control.ic_papers.mmd_parse import parse_mmd, normalize_title
from neo4j_control.ic_papers.settings import load_ic_settings


class IcPapersTests(unittest.TestCase):
    def test_parse_sample_mmd(self) -> None:
        text = Path(__file__).parent.joinpath("fixtures/sample_ic_paper.mmd").read_text()
        parsed = parse_mmd(text)
        self.assertIn("Graph RAG", parsed.title)
        self.assertEqual(parsed.doi, "10.5555/ic-papers.sample.2026")
        self.assertGreaterEqual(len(parsed.authors), 1)
        self.assertTrue(parsed.body)

    def test_chunking_produces_multiple(self) -> None:
        body = "## A\n" + ("word " * 2000) + "\n## B\n" + ("term " * 2000)
        chunks = chunk_text(body)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all("index" in c for c in chunks))

    def test_normalize_title(self) -> None:
        self.assertEqual(normalize_title("Hello, World!"), "hello world")

    def test_settings_defaults(self) -> None:
        settings = load_ic_settings()
        self.assertEqual(settings.embedding_model, "text-embedding-3-large")
        self.assertEqual(settings.embedding_dimensions, 3072)


if __name__ == "__main__":
    unittest.main()