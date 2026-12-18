from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

from .chunking import DeterministicChunker
from .embeddings import EmbeddingProvider
from .models import (
    DocumentType,
    KnowledgeChunk,
    KnowledgeDocument,
    Sensitivity,
    SourceType,
)
from .repository import KnowledgeRepository


SUPPORTED_EXTENSIONS = frozenset({".txt", ".md"})


class DocumentParser(Protocol):
    extensions: frozenset[str]

    def parse(self, path: Path, data: bytes) -> str: ...


class PlainTextDocumentParser:
    extensions = SUPPORTED_EXTENSIONS

    def parse(self, path: Path, data: bytes) -> str:
        del path
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise KnowledgeIngestionError("Document must be UTF-8 text") from exc


class KnowledgeIngestionError(ValueError):
    """A deliberate local ingestion request failed validation."""


@dataclass(frozen=True, slots=True)
class IngestionResult:
    document: KnowledgeDocument
    duplicate: bool = False
    new_version: bool = False
    chunk_count: int = 0


class KnowledgeIngestor:
    def __init__(
        self,
        repository: KnowledgeRepository,
        chunker: DeterministicChunker,
        embeddings: EmbeddingProvider,
        *,
        max_file_size_bytes: int,
        parser: DocumentParser | None = None,
        clock=None,
    ) -> None:
        self.repository = repository
        self.chunker = chunker
        self.embeddings = embeddings
        self.max_file_size_bytes = max_file_size_bytes
        self.parser = parser or PlainTextDocumentParser()
        self.clock = clock or (lambda: datetime.now(UTC))

    def ingest_file(
        self,
        path: Path | str,
        *,
        document_type: DocumentType | str = DocumentType.OTHER,
        title: str | None = None,
        sensitivity: Sensitivity | str = Sensitivity.PERSONAL,
        metadata: dict[str, object] | None = None,
    ) -> IngestionResult:
        raw = str(path).strip()
        parsed = urlparse(raw)
        if "://" in raw or parsed.scheme.casefold() in {"http", "https", "ftp"}:
            raise KnowledgeIngestionError("Remote URL ingestion is not supported")
        candidate = Path(path).expanduser()
        if not candidate.is_file():
            raise KnowledgeIngestionError("The requested local document was not found")
        suffix = candidate.suffix.casefold()
        if suffix not in self.parser.extensions:
            raise KnowledgeIngestionError(
                f"Unsupported document type {suffix or '<none>'}; use .txt or .md"
            )
        size = candidate.stat().st_size
        if size > self.max_file_size_bytes:
            raise KnowledgeIngestionError("Document exceeds the configured size limit")
        data = candidate.read_bytes()
        if len(data) != size or len(data) > self.max_file_size_bytes:
            raise KnowledgeIngestionError("Document changed or exceeded the size limit while reading")
        text = self.parser.parse(candidate, data)
        safe_name = _safe_filename(candidate.name)
        return self._ingest(
            text,
            title=title or candidate.stem,
            document_type=document_type,
            source_type=SourceType.LOCAL_FILE,
            source_reference=str(candidate.resolve()),
            original_filename=safe_name,
            lineage_key=f"local_file:{candidate.resolve()}",
            sensitivity=sensitivity,
            metadata=metadata,
        )

    def ingest_text(
        self,
        text: str,
        *,
        title: str,
        document_type: DocumentType | str,
        source_reference: str,
        sensitivity: Sensitivity | str = Sensitivity.PERSONAL,
        source_type: SourceType | str = SourceType.GENERATED_FIXTURE,
        metadata: dict[str, object] | None = None,
    ) -> IngestionResult:
        if SourceType(source_type) not in {SourceType.GENERATED_FIXTURE, SourceType.MANUALLY_ENTERED}:
            raise KnowledgeIngestionError("Text ingestion supports only explicit manual or generated-fixture sources")
        raw = text.encode("utf-8")
        if len(raw) > self.max_file_size_bytes:
            raise KnowledgeIngestionError("Document exceeds the configured size limit")
        source = _plain(source_reference, 1000)
        return self._ingest(
            text,
            title=title,
            document_type=document_type,
            source_type=source_type,
            source_reference=source,
            original_filename=None,
            lineage_key=f"{SourceType(source_type).value}:{source}",
            sensitivity=sensitivity,
            metadata=metadata,
        )

    def _ingest(
        self,
        text: str,
        *,
        title: str,
        document_type: DocumentType | str,
        source_type: SourceType | str,
        source_reference: str,
        original_filename: str | None,
        lineage_key: str,
        sensitivity: Sensitivity | str,
        metadata: dict[str, object] | None,
    ) -> IngestionResult:
        normalized_content = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()
        content_hash = hashlib.sha256(normalized_content.encode("utf-8")).hexdigest()
        duplicate = self.repository.find_document_by_hash(content_hash)
        if duplicate is not None:
            return IngestionResult(
                duplicate,
                duplicate=True,
                chunk_count=len(self.repository.list_chunks(duplicate.id or 0)),
            )
        drafts = self.chunker.chunk(text)
        if not drafts:
            raise KnowledgeIngestionError("Document contains no ingestible text")
        previous = self.repository.latest_document_for_lineage(lineage_key)
        now = self.clock().astimezone(UTC)
        document = KnowledgeDocument(
            title=_plain(title, 300),
            document_type=document_type,
            source_type=source_type,
            source_reference=source_reference,
            original_filename=original_filename,
            lineage_key=lineage_key,
            content_hash=content_hash,
            version=1 if previous is None else previous.version + 1,
            supersedes_document_id=None if previous is None else previous.id,
            sensitivity=sensitivity,
            metadata_json=json.dumps(_safe_metadata(metadata or {}), sort_keys=True),
            chunker_version=self.chunker.version,
            chunker_config_json=json.dumps(self.chunker.config, sort_keys=True),
            ingested_at=now,
            updated_at=now,
        )
        chunks = tuple(
            KnowledgeChunk(
                document_id=1,
                chunk_index=draft.index,
                text=draft.text,
                content_hash=draft.content_hash,
                character_count=draft.character_count,
                token_count=draft.token_count,
                section_heading=draft.section_heading,
                source_locator=draft.source_locator,
                created_at=now,
            )
            for draft in drafts
        )
        vectors = self.embeddings.embed_documents([chunk.text for chunk in chunks])
        persisted = self.repository.create_indexed_document(
            document,
            chunks,
            vectors,
            embedding_provider=self.embeddings.provider,
            embedding_model=self.embeddings.model,
            embedding_version=self.embeddings.version,
            embedding_dimensions=self.embeddings.dimensions,
        )
        return IngestionResult(
            persisted,
            duplicate=False,
            new_version=previous is not None,
            chunk_count=len(chunks),
        )


def _safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(value).name)
    return cleaned.strip(" ._")[:255] or "document.txt"


def _safe_metadata(value: dict[str, object]) -> dict[str, object]:
    result: dict[str, object] = {}
    for raw_key, raw_value in value.items():
        key = re.sub(r"[^a-z0-9_.-]+", "_", str(raw_key).casefold()).strip("_")[:80]
        if not key:
            continue
        if isinstance(raw_value, (str, int, float, bool)) or raw_value is None:
            result[key] = raw_value if not isinstance(raw_value, str) else _plain(raw_value, 1000)
    encoded = json.dumps(result)
    if len(encoded) > 10_000:
        raise KnowledgeIngestionError("Document metadata exceeds the safe limit")
    return result


def _plain(value: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise KnowledgeIngestionError("Document metadata must be text")
    cleaned = " ".join(value.replace("\x00", "").split()).strip()
    if not cleaned:
        raise KnowledgeIngestionError("Required document metadata cannot be empty")
    return cleaned[:maximum]


__all__ = [
    "DocumentParser", "IngestionResult", "KnowledgeIngestionError", "KnowledgeIngestor",
    "PlainTextDocumentParser", "SUPPORTED_EXTENSIONS",
]
