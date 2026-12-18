from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime

from app.core.database import SQLiteDatabase

from .models import (
    DocumentStatus,
    DocumentType,
    InterviewStory,
    KnowledgeChunk,
    KnowledgeDocument,
    Sensitivity,
    SourceType,
    StoryStatus,
)


class KnowledgeRepository(SQLiteDatabase):
    """Parameterized SQLite persistence owned exclusively by Knowledge."""

    def find_document_by_hash(self, content_hash: str) -> KnowledgeDocument | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM knowledge_documents WHERE content_hash = ?",
                (content_hash,),
            ).fetchone()
        return None if row is None else self._document(row)

    def latest_document_for_lineage(self, lineage_key: str) -> KnowledgeDocument | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM knowledge_documents
                WHERE lineage_key = ?
                ORDER BY version DESC, id DESC LIMIT 1
                """,
                (lineage_key,),
            ).fetchone()
        return None if row is None else self._document(row)

    def create_indexed_document(
        self,
        document: KnowledgeDocument,
        chunks: Sequence[KnowledgeChunk],
        vectors: Sequence[Sequence[float]],
        *,
        embedding_provider: str,
        embedding_model: str,
        embedding_version: str,
        embedding_dimensions: int,
    ) -> KnowledgeDocument:
        if document.id is not None:
            raise ValueError("new knowledge document cannot already have an id")
        if len(chunks) != len(vectors):
            raise ValueError("each chunk requires exactly one embedding")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if document.supersedes_document_id is not None:
                connection.execute(
                    "UPDATE knowledge_documents SET status = 'inactive', updated_at = ? WHERE id = ?",
                    (document.updated_at.isoformat(), document.supersedes_document_id),
                )
            cursor = connection.execute(
                """
                INSERT INTO knowledge_documents (
                    title, document_type, source_type, source_reference,
                    original_filename, lineage_key, content_hash, version,
                    supersedes_document_id, sensitivity, status, ingested_at,
                    updated_at, metadata_json, chunker_version, chunker_config_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._document_values(document),
            )
            document_id = int(cursor.lastrowid)
            for chunk, vector in zip(chunks, vectors, strict=True):
                if chunk.document_id != document_id:
                    chunk = replace(chunk, document_id=document_id)
                chunk_cursor = connection.execute(
                    """
                    INSERT INTO knowledge_chunks (
                        document_id, chunk_index, text, content_hash,
                        character_count, token_count, section_heading,
                        source_locator, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    self._chunk_values(chunk),
                )
                chunk_id = int(chunk_cursor.lastrowid)
                self._insert_embedding(
                    connection,
                    chunk_id,
                    vector,
                    provider=embedding_provider,
                    model=embedding_model,
                    version=embedding_version,
                    dimensions=embedding_dimensions,
                    created_at=chunk.created_at,
                )
            self._upsert_index_metadata(
                connection,
                document,
                embedding_provider,
                embedding_model,
                embedding_dimensions,
                embedding_version,
            )
        return replace(document, id=document_id)

    def replace_document_index(
        self,
        document: KnowledgeDocument,
        chunks: Sequence[KnowledgeChunk],
        vectors: Sequence[Sequence[float]],
        *,
        embedding_provider: str,
        embedding_model: str,
        embedding_version: str,
        embedding_dimensions: int,
    ) -> None:
        if document.id is None:
            raise ValueError("cannot reindex an unpersisted document")
        if len(chunks) != len(vectors):
            raise ValueError("each chunk requires exactly one embedding")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM knowledge_chunks WHERE document_id = ?", (document.id,)
            )
            for chunk, vector in zip(chunks, vectors, strict=True):
                value = replace(chunk, document_id=document.id, id=None)
                cursor = connection.execute(
                    """
                    INSERT INTO knowledge_chunks (
                        document_id, chunk_index, text, content_hash,
                        character_count, token_count, section_heading,
                        source_locator, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    self._chunk_values(value),
                )
                self._insert_embedding(
                    connection,
                    int(cursor.lastrowid),
                    vector,
                    provider=embedding_provider,
                    model=embedding_model,
                    version=embedding_version,
                    dimensions=embedding_dimensions,
                    created_at=value.created_at,
                )
            connection.execute(
                """
                UPDATE knowledge_documents SET
                    chunker_version = ?, chunker_config_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    document.chunker_version,
                    document.chunker_config_json,
                    document.updated_at.isoformat(),
                    document.id,
                ),
            )
            self._upsert_index_metadata(
                connection,
                document,
                embedding_provider,
                embedding_model,
                embedding_dimensions,
                embedding_version,
            )

    def replace_embeddings(
        self,
        document: KnowledgeDocument,
        chunks: Sequence[KnowledgeChunk],
        vectors: Sequence[Sequence[float]],
        *,
        embedding_provider: str,
        embedding_model: str,
        embedding_version: str,
        embedding_dimensions: int,
    ) -> None:
        if document.id is None or len(chunks) != len(vectors):
            raise ValueError("persisted document chunks and embeddings must align")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for chunk, vector in zip(chunks, vectors, strict=True):
                if chunk.id is None or chunk.document_id != document.id:
                    raise ValueError("cannot reindex an unrelated or unpersisted chunk")
                connection.execute(
                    "DELETE FROM knowledge_embeddings WHERE chunk_id = ?", (chunk.id,)
                )
                self._insert_embedding(
                    connection,
                    chunk.id,
                    vector,
                    provider=embedding_provider,
                    model=embedding_model,
                    version=embedding_version,
                    dimensions=embedding_dimensions,
                    created_at=document.updated_at,
                )
            self._upsert_index_metadata(
                connection,
                document,
                embedding_provider,
                embedding_model,
                embedding_dimensions,
                embedding_version,
            )

    def get_document(self, document_id: int) -> KnowledgeDocument | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM knowledge_documents WHERE id = ?", (document_id,)
            ).fetchone()
        return None if row is None else self._document(row)

    def list_documents(
        self,
        *,
        active_only: bool = False,
        document_types: Sequence[DocumentType | str] | None = None,
        limit: int = 500,
    ) -> tuple[KnowledgeDocument, ...]:
        clauses: list[str] = []
        parameters: list[object] = []
        if active_only:
            clauses.append("status = 'active'")
        if document_types:
            values = tuple(DocumentType(value).value for value in document_types)
            clauses.append(f"document_type IN ({','.join('?' for _ in values)})")
            parameters.extend(values)
        parameters.append(_limit(limit))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM knowledge_documents {where}
                ORDER BY status ASC, updated_at DESC, id DESC LIMIT ?
                """,
                parameters,
            ).fetchall()
        return tuple(self._document(row) for row in rows)

    def list_chunks(self, document_id: int) -> tuple[KnowledgeChunk, ...]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM knowledge_chunks WHERE document_id = ? ORDER BY chunk_index",
                (document_id,),
            ).fetchall()
        return tuple(self._chunk(row) for row in rows)

    def get_chunk_with_document(
        self, chunk_id: int
    ) -> tuple[KnowledgeDocument, KnowledgeChunk] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT d.*, c.id AS c_id, c.document_id AS c_document_id,
                       c.chunk_index AS c_chunk_index, c.text AS c_text,
                       c.content_hash AS c_content_hash,
                       c.character_count AS c_character_count,
                       c.token_count AS c_token_count,
                       c.section_heading AS c_section_heading,
                       c.source_locator AS c_source_locator,
                       c.created_at AS c_created_at
                FROM knowledge_chunks c
                JOIN knowledge_documents d ON d.id = c.document_id
                WHERE c.id = ?
                """,
                (chunk_id,),
            ).fetchone()
        return None if row is None else (self._document(row), self._prefixed_chunk(row))

    def set_document_status(
        self, document_id: int, status: DocumentStatus | str, updated_at: datetime
    ) -> KnowledgeDocument | None:
        value = DocumentStatus(status)
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE knowledge_documents SET status = ?, updated_at = ? WHERE id = ?",
                (value.value, updated_at.astimezone(UTC).isoformat(), document_id),
            )
        return self.get_document(document_id) if cursor.rowcount else None

    def delete_document(self, document_id: int) -> bool:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                DELETE FROM knowledge_story_evidence
                WHERE chunk_id IN (SELECT id FROM knowledge_chunks WHERE document_id = ?)
                """,
                (document_id,),
            )
            connection.execute(
                """
                UPDATE knowledge_stories SET status = 'inactive'
                WHERE status != 'inactive'
                  AND NOT EXISTS (
                      SELECT 1 FROM knowledge_story_evidence se
                      WHERE se.story_id = knowledge_stories.id
                  )
                """
            )
            cursor = connection.execute(
                "DELETE FROM knowledge_documents WHERE id = ?", (document_id,)
            )
        return cursor.rowcount == 1

    def lexical_candidates(
        self,
        match_query: str,
        *,
        document_types: Sequence[DocumentType | str] | None = None,
        sensitivities: Sequence[Sensitivity | str] | None = None,
        limit: int = 10,
    ) -> tuple[tuple[KnowledgeDocument, KnowledgeChunk, float], ...]:
        clauses = ["d.status = 'active'", "knowledge_chunks_fts MATCH ?"]
        parameters: list[object] = [match_query]
        _append_filter(clauses, parameters, "d.document_type", DocumentType, document_types)
        _append_filter(clauses, parameters, "d.sensitivity", Sensitivity, sensitivities)
        parameters.append(_limit(limit))
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT d.*, c.id AS c_id, c.document_id AS c_document_id,
                       c.chunk_index AS c_chunk_index, c.text AS c_text,
                       c.content_hash AS c_content_hash,
                       c.character_count AS c_character_count,
                       c.token_count AS c_token_count,
                       c.section_heading AS c_section_heading,
                       c.source_locator AS c_source_locator,
                       c.created_at AS c_created_at,
                       bm25(knowledge_chunks_fts) AS lexical_score
                FROM knowledge_chunks_fts
                JOIN knowledge_chunks c ON c.id = knowledge_chunks_fts.rowid
                JOIN knowledge_documents d ON d.id = c.document_id
                WHERE {' AND '.join(clauses)}
                ORDER BY lexical_score ASC, c.id ASC LIMIT ?
                """,
                parameters,
            ).fetchall()
        return tuple((self._document(row), self._prefixed_chunk(row), float(row["lexical_score"])) for row in rows)

    def semantic_candidates(
        self,
        *,
        document_types: Sequence[DocumentType | str] | None = None,
        sensitivities: Sequence[Sensitivity | str] | None = None,
    ) -> tuple[tuple[KnowledgeDocument, KnowledgeChunk, str, str, int, str, list[float]], ...]:
        clauses = ["d.status = 'active'"]
        parameters: list[object] = []
        _append_filter(clauses, parameters, "d.document_type", DocumentType, document_types)
        _append_filter(clauses, parameters, "d.sensitivity", Sensitivity, sensitivities)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT d.*, c.id AS c_id, c.document_id AS c_document_id,
                       c.chunk_index AS c_chunk_index, c.text AS c_text,
                       c.content_hash AS c_content_hash,
                       c.character_count AS c_character_count,
                       c.token_count AS c_token_count,
                       c.section_heading AS c_section_heading,
                       c.source_locator AS c_source_locator,
                       c.created_at AS c_created_at,
                       e.provider, e.model, e.dimensions, e.provider_version, e.vector_json
                FROM knowledge_embeddings e
                JOIN knowledge_chunks c ON c.id = e.chunk_id
                JOIN knowledge_documents d ON d.id = c.document_id
                WHERE {' AND '.join(clauses)}
                ORDER BY c.id ASC
                """,
                parameters,
            ).fetchall()
        return tuple(
            (
                self._document(row), self._prefixed_chunk(row), row["provider"],
                row["model"], int(row["dimensions"]), row["provider_version"],
                [float(value) for value in json.loads(row["vector_json"])],
            )
            for row in rows
        )

    def index_metadata(self) -> dict[str, object] | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM knowledge_index_metadata WHERE id = 1").fetchone()
        return None if row is None else dict(row)

    def create_story(
        self,
        story: InterviewStory,
        evidence: Sequence[tuple[int, str]],
    ) -> InterviewStory:
        if story.id is not None or not evidence:
            raise ValueError("a new story requires supporting evidence")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                INSERT INTO knowledge_stories (
                    title, situation, task, action, result, themes_json,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    story.title, story.situation, story.task, story.action, story.result,
                    json.dumps(story.themes), story.status.value,
                    story.created_at.isoformat(), story.updated_at.isoformat(),
                ),
            )
            story_id = int(cursor.lastrowid)
            for chunk_id, field_name in evidence:
                connection.execute(
                    """
                    INSERT INTO knowledge_story_evidence (story_id, chunk_id, field_name, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (story_id, chunk_id, field_name, story.created_at.isoformat()),
                )
        return replace(story, id=story_id)

    def list_stories(self, *, theme: str | None = None, active_only: bool = True) -> tuple[InterviewStory, ...]:
        clauses = ["status != 'inactive'"] if active_only else []
        parameters: list[object] = []
        if theme:
            clauses.append("themes_json LIKE ? ESCAPE '\\'")
            safe = theme.casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            parameters.append(f'%"{safe}"%')
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM knowledge_stories {where} ORDER BY updated_at DESC, id DESC",
                parameters,
            ).fetchall()
        return tuple(self._story(row) for row in rows)

    def story_evidence(self, story_id: int) -> tuple[tuple[KnowledgeDocument, KnowledgeChunk, str], ...]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT d.*, c.id AS c_id, c.document_id AS c_document_id,
                       c.chunk_index AS c_chunk_index, c.text AS c_text,
                       c.content_hash AS c_content_hash,
                       c.character_count AS c_character_count,
                       c.token_count AS c_token_count,
                       c.section_heading AS c_section_heading,
                       c.source_locator AS c_source_locator,
                       c.created_at AS c_created_at, se.field_name
                FROM knowledge_story_evidence se
                JOIN knowledge_chunks c ON c.id = se.chunk_id
                JOIN knowledge_documents d ON d.id = c.document_id
                WHERE se.story_id = ? AND d.status = 'active'
                ORDER BY c.document_id, c.chunk_index, se.field_name
                """,
                (story_id,),
            ).fetchall()
        return tuple((self._document(row), self._prefixed_chunk(row), row["field_name"]) for row in rows)

    @staticmethod
    def _document_values(value: KnowledgeDocument) -> tuple[object, ...]:
        return (
            value.title, value.document_type.value, value.source_type.value,
            value.source_reference, value.original_filename, value.lineage_key,
            value.content_hash, value.version, value.supersedes_document_id,
            value.sensitivity.value, value.status.value, value.ingested_at.isoformat(),
            value.updated_at.isoformat(), value.metadata_json, value.chunker_version,
            value.chunker_config_json,
        )

    @staticmethod
    def _chunk_values(value: KnowledgeChunk) -> tuple[object, ...]:
        return (
            value.document_id, value.chunk_index, value.text, value.content_hash,
            value.character_count, value.token_count, value.section_heading,
            value.source_locator, value.created_at.isoformat(),
        )

    @staticmethod
    def _insert_embedding(connection: sqlite3.Connection, chunk_id: int, vector: Sequence[float], *, provider: str, model: str, version: str, dimensions: int, created_at: datetime) -> None:
        values = [float(value) for value in vector]
        if len(values) != dimensions:
            raise ValueError("embedding vector dimensions do not match provider metadata")
        connection.execute(
            """
            INSERT INTO knowledge_embeddings (
                chunk_id, provider, model, dimensions, provider_version,
                vector_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (chunk_id, provider, model, dimensions, version, json.dumps(values), created_at.isoformat()),
        )

    @staticmethod
    def _upsert_index_metadata(connection: sqlite3.Connection, document: KnowledgeDocument, provider: str, model: str, dimensions: int, version: str) -> None:
        connection.execute(
            """
            INSERT INTO knowledge_index_metadata (
                id, chunker_version, chunker_config_json, embedding_provider,
                embedding_model, embedding_dimensions, embedding_version, indexed_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                chunker_version=excluded.chunker_version,
                chunker_config_json=excluded.chunker_config_json,
                embedding_provider=excluded.embedding_provider,
                embedding_model=excluded.embedding_model,
                embedding_dimensions=excluded.embedding_dimensions,
                embedding_version=excluded.embedding_version,
                indexed_at=excluded.indexed_at
            """,
            (document.chunker_version, document.chunker_config_json, provider, model, dimensions, version, document.updated_at.isoformat()),
        )

    @staticmethod
    def _document(row: sqlite3.Row) -> KnowledgeDocument:
        return KnowledgeDocument(
            id=row["id"], title=row["title"], document_type=row["document_type"],
            source_type=row["source_type"], source_reference=row["source_reference"],
            original_filename=row["original_filename"], lineage_key=row["lineage_key"],
            content_hash=row["content_hash"], version=row["version"],
            supersedes_document_id=row["supersedes_document_id"], sensitivity=row["sensitivity"],
            status=row["status"], ingested_at=datetime.fromisoformat(row["ingested_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]), metadata_json=row["metadata_json"],
            chunker_version=row["chunker_version"], chunker_config_json=row["chunker_config_json"],
        )

    @staticmethod
    def _chunk(row: sqlite3.Row) -> KnowledgeChunk:
        return KnowledgeChunk(
            id=row["id"], document_id=row["document_id"], chunk_index=row["chunk_index"],
            text=row["text"], content_hash=row["content_hash"],
            character_count=row["character_count"], token_count=row["token_count"],
            section_heading=row["section_heading"], source_locator=row["source_locator"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    @staticmethod
    def _prefixed_chunk(row: sqlite3.Row) -> KnowledgeChunk:
        return KnowledgeChunk(
            id=row["c_id"], document_id=row["c_document_id"], chunk_index=row["c_chunk_index"],
            text=row["c_text"], content_hash=row["c_content_hash"],
            character_count=row["c_character_count"], token_count=row["c_token_count"],
            section_heading=row["c_section_heading"], source_locator=row["c_source_locator"],
            created_at=datetime.fromisoformat(row["c_created_at"]),
        )

    @staticmethod
    def _story(row: sqlite3.Row) -> InterviewStory:
        return InterviewStory(
            id=row["id"], title=row["title"], situation=row["situation"], task=row["task"],
            action=row["action"], result=row["result"], themes=tuple(json.loads(row["themes_json"])),
            status=StoryStatus(row["status"]), created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )


def _append_filter(clauses: list[str], parameters: list[object], column: str, enum_type: type, values: Sequence | None) -> None:
    if not values:
        return
    normalized = tuple(enum_type(value).value for value in values)
    clauses.append(f"{column} IN ({','.join('?' for _ in normalized)})")
    parameters.extend(normalized)


def _limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5000:
        raise ValueError("limit must be from 1 to 5000")
    return value


__all__ = ["KnowledgeRepository"]
