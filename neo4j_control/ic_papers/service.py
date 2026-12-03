"""Neo4j graph writes for ic-papers ingestion and search."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from neo4j_control.audit import audit
from neo4j_control.ic_papers.chunking import chunk_text
from neo4j_control.ic_papers.constants import IC_PAPERS_STACK
from neo4j_control.ic_papers.dedupe import DuplicateMatch, find_duplicate
from neo4j_control.ic_papers.embeddings import EmbeddingError, embed_texts
from neo4j_control.ic_papers.library import library_root, slug_id, store_artifacts
from neo4j_control.ic_papers.mathpix import MathpixError, pdf_to_mmd
from neo4j_control.ic_papers.mmd_parse import normalize_title, parse_mmd
from neo4j_control.ic_papers.schema import ensure_schema
from neo4j_control.ic_papers.settings import IcPapersSettings, load_ic_settings
from neo4j_control.services.docker_neo4j import Neo4jDockerService, read_stack_password
from neo4j_control.services.stack_policy import load_stack_control


class IngestError(RuntimeError):
    pass


def _driver_for_stack(stack: str = IC_PAPERS_STACK):
    svc = Neo4jDockerService()
    inst = svc.registry.get(stack)
    if not inst:
        raise IngestError(f"Unknown stack: {stack}")
    password = read_stack_password(Path(inst.compose_dir))
    if not password:
        raise IngestError("Missing stack password")
    driver = GraphDatabase.driver(inst.bolt_uri, auth=("neo4j", password))
    return driver, inst, svc.settings


def ingest_pdf_path(
    pdf_path: Path,
    *,
    confirm_merge: bool = False,
    stack: str = IC_PAPERS_STACK,
) -> dict[str, Any]:
    settings = load_ic_settings()
    pdf_bytes = pdf_path.read_bytes()
    if settings.mathpix_configured:
        try:
            mmd_text = pdf_to_mmd(pdf_path, settings)
        except MathpixError as exc:
            raise IngestError(str(exc)) from exc
    else:
        raise IngestError(
            "MATHPIX_APP_ID/KEY not set; upload .mmd or configure Mathpix in Settings."
        )
    result = ingest_mmd_text(mmd_text, confirm_merge=confirm_merge, source_label="pdf", stack=stack)
    if result.get("ok") and result.get("paper_id"):
        store_artifacts(result["paper_id"], mmd_text=mmd_text, pdf_bytes=pdf_bytes)
    return result


def ingest_mmd_text(
    mmd_text: str,
    *,
    confirm_merge: bool = False,
    source_label: str = "upload",
    stack: str = IC_PAPERS_STACK,
) -> dict[str, Any]:
    parsed = parse_mmd(mmd_text)
    settings = load_ic_settings()
    driver, inst, app_settings = _driver_for_stack(stack)
    try:
        password = read_stack_password(Path(inst.compose_dir)) or ""
        ensure_schema(inst.bolt_uri, password)
        with driver.session(database=load_stack_control(inst).database) as session:
            dup = find_duplicate(session, doi=parsed.doi, title=parsed.title, year=parsed.year)
            if dup and not confirm_merge:
                return {
                    "ok": False,
                    "needs_confirmation": True,
                    "match": asdict(dup),
                    "message": (
                        f"Duplicate found via {dup.match_type}. "
                        "Call again with confirm_merge=true to merge into that paper."
                    ),
                }
            paper_id = dup.paper_id if dup and confirm_merge else slug_id(parsed.title, parsed.doi)
            paths = store_artifacts(paper_id, mmd_text=mmd_text, pdf_bytes=None)
            chunks = chunk_text(parsed.body)
            embed_status = "pending"
            vectors: list[list[float]] = []
            if settings.openai_configured and chunks:
                try:
                    vectors = embed_texts([c["text"] for c in chunks], settings)
                    embed_status = "done"
                except EmbeddingError:
                    embed_status = "pending"

            session.execute_write(
                _write_paper_tx,
                paper_id,
                parsed,
                chunks,
                vectors,
                settings,
                embed_status,
                paths,
                source_label,
                merge=dup is not None and confirm_merge,
            )
        audit(
            "ic_papers.ingest",
            instance=stack,
            result="ok",
            detail={
                "paper_id": paper_id,
                "chunks": len(chunks),
                "embed_status": embed_status,
                "source": source_label,
            },
            settings=app_settings,
        )
        return {
            "ok": True,
            "paper_id": paper_id,
            "chunks": len(chunks),
            "embed_status": embed_status,
            "library": str(library_root() / paper_id),
        }
    finally:
        driver.close()


def _write_paper_tx(
    tx,
    paper_id: str,
    parsed,
    chunks: list[dict],
    vectors: list[list[float]],
    settings: IcPapersSettings,
    embed_status: str,
    paths: dict[str, str],
    source_label: str,
    *,
    merge: bool,
):
    tx.run(
        """
        MERGE (p:Paper {paperId: $paperId})
        SET p.title = $title,
            p.titleNorm = $titleNorm,
            p.year = $year,
            p.doi = $doi,
            p.fullText = $fullText,
            p.sourceLabel = $sourceLabel,
            p.libraryPath = $libraryPath,
            p.updatedAt = datetime()
        """,
        paperId=paper_id,
        title=parsed.title,
        titleNorm=normalize_title(parsed.title),
        year=parsed.year,
        doi=parsed.doi,
        fullText=parsed.body[:500_000],
        sourceLabel=source_label,
        libraryPath=paths.get("mmd"),
    )
    if parsed.venue:
        tx.run(
            """
            MERGE (v:Venue {name: $name})
            WITH v
            MATCH (p:Paper {paperId: $paperId})
            MERGE (p)-[:PUBLISHED_IN]->(v)
            """,
            name=parsed.venue,
            paperId=paper_id,
        )
    for author in parsed.authors:
        norm = normalize_title(author)
        tx.run(
            """
            MERGE (a:Author {nameNorm: $norm})
            SET a.name = $name
            WITH a
            MATCH (p:Paper {paperId: $paperId})
            MERGE (p)-[:AUTHORED_BY]->(a)
            """,
            norm=norm,
            name=author,
            paperId=paper_id,
        )
    if merge:
        tx.run(
            "MATCH (p:Paper {paperId: $paperId})-[r:HAS_CHUNK]->() DELETE r",
            paperId=paper_id,
        )
        tx.run("MATCH (c:Chunk {paperId: $paperId}) DETACH DELETE c", paperId=paper_id)
    for chunk in chunks:
        chunk_id = f"{paper_id}:{chunk['index']}"
        embedding = vectors[chunk["index"]] if chunk["index"] < len(vectors) else None
        tx.run(
            """
            CREATE (c:Chunk {
                chunkId: $chunkId,
                paperId: $paperId,
                chunkIndex: $chunkIndex,
                section: $section,
                text: $text,
                embedStatus: $embedStatus,
                embeddingModel: $embeddingModel,
                embeddingDim: $embeddingDim
            })
            WITH c
            MATCH (p:Paper {paperId: $paperId})
            MERGE (p)-[:HAS_CHUNK]->(c)
            """,
            chunkId=chunk_id,
            paperId=paper_id,
            chunkIndex=chunk["index"],
            section=chunk["section"],
            text=chunk["text"],
            embedStatus=embed_status,
            embeddingModel=settings.embedding_model if embedding else None,
            embeddingDim=settings.embedding_dimensions if embedding else None,
        )
        if embedding:
            tx.run(
                "MATCH (c:Chunk {chunkId: $chunkId}) SET c.embedding = $embedding",
                chunkId=chunk_id,
                embedding=embedding,
            )


def add_note(
    text: str,
    *,
    paper_id: str | None = None,
    chunk_id: str | None = None,
    stack: str = IC_PAPERS_STACK,
) -> dict[str, Any]:
    if not paper_id and not chunk_id:
        raise IngestError("Provide paper_id or chunk_id")
    note_id = str(uuid.uuid4())
    driver, inst, app_settings = _driver_for_stack(stack)
    try:
        db = load_stack_control(inst).database
        with driver.session(database=db) as session:
            session.run(
                """
                CREATE (n:Note {noteId: $noteId, text: $text, createdAt: datetime()})
                """,
                noteId=note_id,
                text=text,
            )
            if paper_id:
                session.run(
                    """
                    MATCH (n:Note {noteId: $noteId}), (p:Paper {paperId: $paperId})
                    MERGE (n)-[:ANNOTATES]->(p)
                    """,
                    noteId=note_id,
                    paperId=paper_id,
                )
            if chunk_id:
                session.run(
                    """
                    MATCH (n:Note {noteId: $noteId}), (c:Chunk {chunkId: $chunkId})
                    MERGE (n)-[:ANNOTATES]->(c)
                    """,
                    noteId=note_id,
                    chunkId=chunk_id,
                )
        audit(
            "ic_papers.note",
            instance=stack,
            result="ok",
            detail={"note_id": note_id, "paper_id": paper_id, "chunk_id": chunk_id},
            settings=app_settings,
        )
        return {"ok": True, "note_id": note_id}
    finally:
        driver.close()


def get_paper(paper_id: str, *, stack: str = IC_PAPERS_STACK) -> dict[str, Any]:
    driver, inst, _ = _driver_for_stack(stack)
    try:
        db = load_stack_control(inst).database
        with driver.session(database=db) as session:
            rec = session.run(
                """
                MATCH (p:Paper {paperId: $paperId})
                OPTIONAL MATCH (p)-[:AUTHORED_BY]->(a:Author)
                OPTIONAL MATCH (p)-[:PUBLISHED_IN]->(v:Venue)
                OPTIONAL MATCH (p)-[:HAS_CHUNK]->(c:Chunk)
                RETURN p, collect(DISTINCT a.name) AS authors, v.name AS venue,
                       count(c) AS chunkCount
                """,
                paperId=paper_id,
            ).single()
            if not rec:
                return {"ok": False, "message": "Paper not found"}
            paper = dict(rec["p"])
            return {
                "ok": True,
                "paper_id": paper_id,
                "title": paper.get("title"),
                "doi": paper.get("doi"),
                "year": paper.get("year"),
                "authors": rec["authors"],
                "venue": rec["venue"],
                "chunk_count": rec["chunkCount"],
            }
    finally:
        driver.close()


def search_chunks(
    query: str,
    *,
    limit: int = 8,
    stack: str = IC_PAPERS_STACK,
) -> dict[str, Any]:
    settings = load_ic_settings()
    driver, inst, _ = _driver_for_stack(stack)
    try:
        db = load_stack_control(inst).database
        with driver.session(database=db) as session:
            if settings.openai_configured:
                try:
                    vector = embed_texts([query], settings)[0]
                    rows = session.run(
                        """
                        CALL db.index.vector.queryNodes('chunk_embeddings', $k, $vector)
                        YIELD node, score
                        RETURN node.chunkId AS chunkId, node.paperId AS paperId,
                               node.text AS text, score
                        ORDER BY score DESC
                        LIMIT $k
                        """,
                        k=limit,
                        vector=vector,
                    )
                    hits = [dict(r) for r in rows]
                    if hits:
                        return {"ok": True, "mode": "vector", "hits": hits}
                except (EmbeddingError, Exception):
                    pass
            rows = session.run(
                """
                MATCH (c:Chunk)
                WHERE toLower(c.text) CONTAINS toLower($q)
                RETURN c.chunkId AS chunkId, c.paperId AS paperId, c.text AS text
                LIMIT $k
                """,
                q=query,
                k=limit,
            )
            return {
                "ok": True,
                "mode": "keyword",
                "hits": [dict(r) for r in rows],
            }
    finally:
        driver.close()


def embed_pending(stack: str = IC_PAPERS_STACK) -> dict[str, Any]:
    settings = load_ic_settings()
    if not settings.openai_configured:
        return {"ok": False, "message": "OPENAI_API_KEY not set"}
    driver, inst, app_settings = _driver_for_stack(stack)
    updated = 0
    try:
        db = load_stack_control(inst).database
        with driver.session(database=db) as session:
            rows = list(
                session.run(
                    """
                    MATCH (c:Chunk)
                    WHERE c.embedStatus = 'pending'
                    RETURN c.chunkId AS chunkId, c.text AS text
                    LIMIT 64
                    """
                )
            )
            texts = [r["text"] for r in rows]
            if not texts:
                return {"ok": True, "updated": 0}
            vectors = embed_texts(texts, settings)
            for row, vector in zip(rows, vectors, strict=True):
                session.run(
                    """
                    MATCH (c:Chunk {chunkId: $chunkId})
                    SET c.embedding = $embedding,
                        c.embedStatus = 'done',
                        c.embeddingModel = $model,
                        c.embeddingDim = $dim
                    """,
                    chunkId=row["chunkId"],
                    embedding=vector,
                    model=settings.embedding_model,
                    dim=settings.embedding_dimensions,
                )
                updated += 1
        audit(
            "ic_papers.embed_pending",
            instance=stack,
            result="ok",
            detail={"updated": updated},
            settings=app_settings,
        )
        return {"ok": True, "updated": updated}
    finally:
        driver.close()