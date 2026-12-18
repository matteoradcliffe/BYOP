from __future__ import annotations

import json
from collections.abc import Sequence

from app.core.commands import CommandResponse

from .ingestion import IngestionResult
from .models import InterviewStory, KnowledgeAnswer, KnowledgeDocument, RetrievalResult


def render_overview(documents: Sequence[KnowledgeDocument], stories: Sequence[InterviewStory]) -> CommandResponse:
    active = sum(item.status.value == "active" for item in documents)
    return CommandResponse(
        (
            "**Personal Knowledge**",
            f"Active documents: {active}\nStored document versions: {len(documents)}\nEvidence-backed stories: {len(stories)}",
        )
    )


def render_documents(documents: Sequence[KnowledgeDocument]) -> CommandResponse:
    if not documents:
        return CommandResponse(("**Knowledge Documents**", "No Knowledge documents are stored."))
    lines = [
        f"- #{item.id} **{_text(item.title, 140)}** - {item.document_type.value} - v{item.version} - {item.status.value} - {item.sensitivity.value}"
        for item in documents[:50]
    ]
    return CommandResponse(("**Knowledge Documents**", "\n".join(lines)))


def render_document(document: KnowledgeDocument) -> CommandResponse:
    source = document.source_reference or document.source_type.value
    return CommandResponse(
        (
            f"**Knowledge Document #{document.id}**",
            "\n".join(
                (
                    f"Title: {_text(document.title, 300)}",
                    f"Type: {document.document_type.value}",
                    f"Source: {_text(source, 500)}",
                    f"Version: {document.version}",
                    f"Status: {document.status.value}",
                    f"Sensitivity: {document.sensitivity.value}",
                    f"Content hash: {document.content_hash}",
                    f"Chunker: {document.chunker_version}",
                )
            ),
        )
    )


def render_ingestion(result: IngestionResult) -> CommandResponse:
    state = "duplicate content; existing document retained" if result.duplicate else ("new version indexed" if result.new_version else "indexed")
    return CommandResponse(
        (
            "**Knowledge ingestion complete**",
            f"Document #{result.document.id}: {_text(result.document.title, 200)}\nVersion: {result.document.version}\nChunks: {result.chunk_count}\nResult: {state}",
        )
    )


def render_search(query: str, results: Sequence[RetrievalResult], *, debug: bool = False) -> CommandResponse:
    if not results:
        return CommandResponse(("**Knowledge Search**", "No stored evidence matched that query."))
    blocks = [f"**Knowledge Search**\nQuery: {_text(query, 300)}"]
    for index, item in enumerate(results, 1):
        excerpt = " ".join(item.chunk.text.split())
        if len(excerpt) > 500:
            excerpt = excerpt[:497].rsplit(" ", 1)[0] + "..."
        line = f"[{index}] {excerpt}\nSource: {item.citation.label}"
        if debug:
            line += (
                f"\nDebug: document={item.document.id} chunk={item.chunk.id} "
                f"lexical_rank={item.lexical_rank} semantic_rank={item.semantic_rank} "
                f"semantic_score={_score(item.semantic_score)} fused_rank={item.fused_rank} "
                f"fused_score={item.fused_score:.6f}"
            )
        blocks.append(line)
    return CommandResponse(tuple(blocks))


def render_answer(answer: KnowledgeAnswer, *, title: str = "Knowledge Answer") -> CommandResponse:
    return CommandResponse((f"**{title}**", answer.text))


def render_stories(stories: Sequence[InterviewStory]) -> CommandResponse:
    if not stories:
        return CommandResponse(("**Interview Stories**", "No evidence-backed stories are stored."))
    lines = [f"- #{item.id} **{_text(item.title, 160)}** - {', '.join(item.themes)} - {item.status.value}" for item in stories[:50]]
    return CommandResponse(("**Interview Stories**", "\n".join(lines)))


def render_story_created(story: InterviewStory) -> CommandResponse:
    return CommandResponse(("**Interview story created**", f"Story #{story.id}: {_text(story.title, 200)}\nThemes: {', '.join(story.themes)}\nStatus: {story.status.value}"))


def render_reindex(count: int) -> CommandResponse:
    return CommandResponse(("**Knowledge reindex complete**", f"Reindexed {count} active document(s) with the configured local embedding provider."))


def render_export(value: dict[str, object]) -> CommandResponse:
    return CommandResponse(("**Knowledge metadata export**", json.dumps(value, indent=2, sort_keys=True)))


def _text(value: str, maximum: int) -> str:
    cleaned = " ".join(value.replace("`", "'").split())
    return cleaned[:maximum]


def _score(value: float | None) -> str:
    return "none" if value is None else f"{value:.6f}"


__all__ = [
    "render_answer", "render_document", "render_documents", "render_export", "render_ingestion",
    "render_overview", "render_reindex", "render_search", "render_stories", "render_story_created",
]
