from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from app.core.actors import ActorContext, OwnerAuthorizationPolicy

from .config import KnowledgeConfig
from .embeddings import EmbeddingProvider
from .ingestion import IngestionResult, KnowledgeIngestor
from .models import (
    Citation,
    DocumentStatus,
    DocumentType,
    InterviewStory,
    KnowledgeAnswer,
    KnowledgeDocument,
    RetrievalResult,
    Sensitivity,
    SourceType,
)
from .repository import KnowledgeRepository
from .retrieval import DeterministicEvidenceAnswerGenerator, KnowledgeAnswerGenerator, KnowledgeRetriever


class KnowledgeNotFoundError(LookupError):
    pass


class KnowledgeApplicationService:
    """Authorized, evidence-grounded Personal Knowledge workflows."""

    def __init__(
        self,
        repository: KnowledgeRepository,
        ingestor: KnowledgeIngestor,
        retriever: KnowledgeRetriever,
        embeddings: EmbeddingProvider,
        authorization: OwnerAuthorizationPolicy,
        config: KnowledgeConfig,
        *,
        answer_generator: KnowledgeAnswerGenerator | None = None,
        clock=None,
    ) -> None:
        self.repository = repository
        self.ingestor = ingestor
        self.retriever = retriever
        self.embeddings = embeddings
        self.authorization = authorization
        self.config = config
        self.answer_generator = answer_generator or DeterministicEvidenceAnswerGenerator(
            minimum_semantic_score=config.minimum_semantic_score
        )
        self.clock = clock or (lambda: datetime.now(UTC))

    def ingest_file(
        self,
        actor: ActorContext,
        path: Path | str,
        *,
        document_type: DocumentType | str = DocumentType.OTHER,
        title: str | None = None,
        sensitivity: Sensitivity | str | None = None,
    ) -> IngestionResult:
        self.authorization.require_mutation(actor)
        return self.ingestor.ingest_file(
            path,
            document_type=document_type,
            title=title,
            sensitivity=sensitivity or self.config.default_sensitivity,
        )

    def ingest_fixture(
        self,
        actor: ActorContext,
        text: str,
        *,
        title: str,
        document_type: DocumentType | str,
        source_reference: str,
    ) -> IngestionResult:
        self.authorization.require_mutation(actor)
        return self.ingestor.ingest_text(
            text,
            title=title,
            document_type=document_type,
            source_reference=source_reference,
            source_type=SourceType.GENERATED_FIXTURE,
            sensitivity=self.config.default_sensitivity,
        )

    def documents(self, actor: ActorContext, *, include_inactive: bool = False) -> tuple[KnowledgeDocument, ...]:
        self.authorization.require_read(actor)
        return self.repository.list_documents(active_only=not include_inactive)

    def document(self, actor: ActorContext, document_id: int) -> KnowledgeDocument:
        self.authorization.require_read(actor)
        value = self.repository.get_document(_positive_id(document_id))
        if value is None:
            raise KnowledgeNotFoundError(f"Knowledge document {document_id} was not found")
        return value

    def deactivate_document(self, actor: ActorContext, document_id: int) -> KnowledgeDocument:
        self.authorization.require_mutation(actor)
        value = self.repository.set_document_status(
            _positive_id(document_id), DocumentStatus.INACTIVE, self._now()
        )
        if value is None:
            raise KnowledgeNotFoundError(f"Knowledge document {document_id} was not found")
        return value

    def activate_document(self, actor: ActorContext, document_id: int) -> KnowledgeDocument:
        self.authorization.require_mutation(actor)
        value = self.repository.set_document_status(
            _positive_id(document_id), DocumentStatus.ACTIVE, self._now()
        )
        if value is None:
            raise KnowledgeNotFoundError(f"Knowledge document {document_id} was not found")
        return value

    def delete_document(self, actor: ActorContext, document_id: int) -> None:
        self.authorization.require_mutation(actor)
        if not self.repository.delete_document(_positive_id(document_id)):
            raise KnowledgeNotFoundError(f"Knowledge document {document_id} was not found")

    def reindex(self, actor: ActorContext, document_id: int | None = None) -> int:
        self.authorization.require_mutation(actor)
        documents = (
            (self.document(actor, _positive_id(document_id)),)
            if document_id is not None
            else self.repository.list_documents(active_only=True)
        )
        count = 0
        for document in documents:
            chunks = self.repository.list_chunks(document.id or 0)
            if not chunks:
                continue
            vectors = self.embeddings.embed_documents([chunk.text for chunk in chunks])
            self.repository.replace_embeddings(
                replace(document, updated_at=self._now()),
                chunks,
                vectors,
                embedding_provider=self.embeddings.provider,
                embedding_model=self.embeddings.model,
                embedding_version=self.embeddings.version,
                embedding_dimensions=self.embeddings.dimensions,
            )
            count += 1
        return count

    def search(
        self,
        actor: ActorContext,
        query: str,
        *,
        mode: str = "hybrid",
        document_types: tuple[DocumentType | str, ...] | None = None,
    ) -> tuple[RetrievalResult, ...]:
        self.authorization.require_read(actor)
        cleaned = _query(query)
        if mode == "lexical":
            return self.retriever.lexical(cleaned, document_types=document_types)
        if mode == "semantic":
            return self.retriever.semantic(cleaned, document_types=document_types)
        if mode != "hybrid":
            raise ValueError("Knowledge search mode must be lexical, semantic, or hybrid")
        return self.retriever.hybrid(cleaned, document_types=document_types)

    def ask(
        self,
        actor: ActorContext,
        query: str,
        *,
        document_types: tuple[DocumentType | str, ...] | None = None,
    ) -> KnowledgeAnswer:
        cleaned = _query(query)
        evidence = self.search(actor, cleaned, mode="hybrid", document_types=document_types)
        return self.answer_generator.generate(cleaned, evidence)

    def project(self, actor: ActorContext, name: str) -> KnowledgeAnswer:
        query = _query(name)
        evidence = self.search(
            actor,
            query,
            mode="hybrid",
            document_types=(DocumentType.PROJECT,),
        )
        exact_ids = {
            item.document.id
            for item in evidence
            if item.document.title.casefold() == query.casefold()
        }
        if exact_ids:
            evidence = tuple(item for item in evidence if item.document.id in exact_ids)
        elif len({item.document.id for item in evidence}) > 1:
            return KnowledgeAnswer(
                query=query,
                text=(
                    "More than one stored project matches that name. "
                    "Use a more specific project title so I do not mix evidence."
                ),
                abstained=True,
            )
        return self.answer_generator.generate(query, evidence)

    def interview(self, actor: ActorContext, topic: str, *, career_context: str | None = None) -> KnowledgeAnswer:
        query = _query(topic)
        if career_context:
            query = f"{query} {_query(career_context)}"
        return self.ask(actor, query)

    def create_story(
        self,
        actor: ActorContext,
        *,
        title: str,
        themes: tuple[str, ...],
        evidence_chunk_ids: tuple[int, ...],
        situation: str | None = None,
        task: str | None = None,
        action: str | None = None,
        result: str | None = None,
        reviewed: bool = False,
    ) -> InterviewStory:
        self.authorization.require_mutation(actor)
        chunks = []
        for chunk_id in dict.fromkeys(evidence_chunk_ids):
            value = self.repository.get_chunk_with_document(_positive_id(chunk_id))
            if value is None or value[0].status is not DocumentStatus.ACTIVE:
                raise KnowledgeNotFoundError(f"Active evidence chunk {chunk_id} was not found")
            chunks.append(value)
        if not chunks:
            raise ValueError("Interview stories require at least one evidence chunk")
        evidence_text = " ".join(chunk.text for _, chunk in chunks).casefold()
        fields = {"situation": situation, "task": task, "action": action, "result": result}
        for field_name, value in fields.items():
            if value and not _field_supported(value, evidence_text):
                raise ValueError(f"Story {field_name} is not supported by the selected evidence")
        story = InterviewStory(
            title=title,
            themes=themes,
            situation=situation,
            task=task,
            action=action,
            result=result,
            status="reviewed" if reviewed else "draft",
            created_at=self._now(),
            updated_at=self._now(),
        )
        evidence = []
        for _, chunk in chunks:
            for field_name, value in fields.items():
                if value and _field_supported(value, chunk.text.casefold()):
                    evidence.append((chunk.id or 0, field_name))
            if not any(chunk.id == item[0] for item in evidence):
                evidence.append((chunk.id or 0, "general"))
        return self.repository.create_story(story, evidence)

    def stories(self, actor: ActorContext, theme: str | None = None) -> tuple[InterviewStory, ...]:
        self.authorization.require_read(actor)
        return self.repository.list_stories(theme=None if theme is None else _query(theme))

    def story(self, actor: ActorContext, theme: str) -> KnowledgeAnswer:
        self.authorization.require_read(actor)
        values = self.repository.list_stories(theme=_query(theme))
        if not values:
            return self.ask(
                actor,
                theme,
                document_types=(DocumentType.LEADERSHIP, DocumentType.INTERVIEW_STORY, DocumentType.INTERNSHIP, DocumentType.PROJECT),
            )
        story = values[0]
        evidence_rows = self.repository.story_evidence(story.id or 0)
        if not evidence_rows:
            return KnowledgeAnswer(
                query=theme,
                text="I don't have enough stored evidence to answer that confidently.",
                abstained=True,
            )
        unique_evidence = tuple(
            value
            for _, value in sorted(
                {
                    chunk.id: (document, chunk)
                    for document, chunk, _ in evidence_rows
                }.items()
            )
        )
        citations = tuple(
            Citation(
                document_id=document.id or 0,
                chunk_id=chunk.id or 0,
                document_title=document.title,
                document_type=document.document_type,
                version=document.version,
                source_reference=document.source_reference,
                source_locator=chunk.source_locator,
                section_heading=chunk.section_heading,
            )
            for document, chunk in unique_evidence
        )
        lines = [f"Story: {story.title}"]
        for label, value in (("Situation", story.situation), ("Task", story.task), ("Action", story.action), ("Result", story.result)):
            if value:
                lines.append(f"{label}: {value}")
        lines.append("Sources:")
        lines.extend(f"[{index}] {citation.label}" for index, citation in enumerate(citations, 1))
        return KnowledgeAnswer(query=theme, text="\n".join(lines), citations=citations)

    def export_metadata(self, actor: ActorContext) -> dict[str, object]:
        self.authorization.require_read(actor)
        return {
            "documents": [
                {
                    "id": item.id,
                    "title": item.title,
                    "document_type": item.document_type.value,
                    "source_type": item.source_type.value,
                    "version": item.version,
                    "sensitivity": item.sensitivity.value,
                    "status": item.status.value,
                    "content_hash": item.content_hash,
                }
                for item in self.repository.list_documents()
            ],
            "stories": [
                {"id": item.id, "title": item.title, "themes": list(item.themes), "status": item.status.value}
                for item in self.repository.list_stories(active_only=False)
            ],
            "raw_text_included": False,
        }

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None:
            raise ValueError("Knowledge clock must return a timezone-aware datetime")
        return value.astimezone(UTC)


def _query(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Knowledge query must be text")
    cleaned = " ".join(value.replace("\x00", "").split()).strip()
    if not cleaned:
        raise ValueError("Knowledge query cannot be empty")
    return cleaned[:1000]


def _positive_id(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("Knowledge ID must be positive")
    return value


def _field_supported(value: str, evidence: str) -> bool:
    numbers = re.findall(r"\b\d+(?:\.\d+)?%?\b", value)
    if any(number not in evidence for number in numbers):
        return False
    tokens = {
        token for token in re.findall(r"[a-z0-9+#.-]{3,}", value.casefold())
        if token not in {"the", "and", "with", "from", "that", "this", "then", "into"}
    }
    evidence_tokens = set(re.findall(r"[a-z0-9+#.-]{3,}", evidence.casefold()))
    return bool(tokens & evidence_tokens)


__all__ = ["KnowledgeApplicationService", "KnowledgeNotFoundError"]
