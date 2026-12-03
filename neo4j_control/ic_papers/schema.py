"""Constraints and vector index for ic-papers."""

from __future__ import annotations

from neo4j import GraphDatabase

from neo4j_control.ic_papers.settings import load_ic_settings

SCHEMA_STATEMENTS = [
    "CREATE CONSTRAINT paper_id IF NOT EXISTS FOR (p:Paper) REQUIRE p.paperId IS UNIQUE",
    "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.chunkId IS UNIQUE",
    "CREATE CONSTRAINT note_id IF NOT EXISTS FOR (n:Note) REQUIRE n.noteId IS UNIQUE",
    "CREATE CONSTRAINT author_name IF NOT EXISTS FOR (a:Author) REQUIRE a.nameNorm IS UNIQUE",
    "CREATE CONSTRAINT venue_name IF NOT EXISTS FOR (v:Venue) REQUIRE v.name IS UNIQUE",
]


def ensure_schema(bolt_uri: str, password: str, user: str = "neo4j") -> None:
    settings = load_ic_settings()
    dim = settings.embedding_dimensions
    index_name = "chunk_embeddings"
    driver = GraphDatabase.driver(bolt_uri, auth=(user, password))
    try:
        with driver.session() as session:
            for stmt in SCHEMA_STATEMENTS:
                session.run(stmt)
            session.run(
                f"""
                CREATE VECTOR INDEX {index_name} IF NOT EXISTS
                FOR (c:Chunk) ON c.embedding
                OPTIONS {{indexConfig: {{
                    `vector.dimensions`: {dim},
                    `vector.similarity_function`: 'cosine'
                }}}}
                """
            )
    finally:
        driver.close()