from __future__ import annotations

import re
from dataclasses import replace
from typing import Protocol

from .config import KnowledgeConfig
from .embeddings import EmbeddingCompatibilityError, EmbeddingProvider, cosine_similarity
from .models import Citation, DocumentType, KnowledgeAnswer, RetrievalResult, Sensitivity
from .repository import KnowledgeRepository


_QUERY_TOKENS = re.compile(r"[a-z0-9+#.-]{2,}")
_STOPWORDS = frozenset({
    "the", "and", "for", "from", "that", "this", "with", "what", "when", "where",
    "which", "who", "have", "has", "had", "did", "does", "give", "tell", "about",
    "was", "were", "are", "is", "am", "my", "on", "in", "of", "to", "a", "an",
    "into", "your", "you", "use", "used", "related", "experience", "experiences",
    # Identity and fixture-disclaimer words must not, by themselves, make a
    # personal claim look evidence-backed.
    "real", "person", "stored", "evidence",
})
_METRIC_TERMS = frozenset({
    "amount", "count", "decrease", "decreased", "dollars", "increase",
    "increased", "latency", "metric", "metrics", "percent", "percentage",
    "reduction", "reduced", "revenue", "salary", "savings", "users",
})


class KnowledgeRetriever:
    """Offline lexical, semantic, and reciprocal-rank-fusion retrieval."""

    def __init__(self, repository: KnowledgeRepository, embeddings: EmbeddingProvider, config: KnowledgeConfig) -> None:
        self.repository = repository
        self.embeddings = embeddings
        self.config = config

    def lexical(
        self,
        query: str,
        *,
        document_types: tuple[DocumentType | str, ...] | None = None,
        sensitivities: tuple[Sensitivity | str, ...] | None = None,
    ) -> tuple[RetrievalResult, ...]:
        expression = _fts_expression(query)
        if not expression:
            return ()
        rows = self.repository.lexical_candidates(
            expression,
            document_types=document_types,
            sensitivities=sensitivities,
            limit=self.config.lexical_limit,
        )
        return tuple(
            RetrievalResult(
                document=document,
                chunk=chunk,
                citation=_citation(document, chunk),
                lexical_rank=rank,
                lexical_score=score,
            )
            for rank, (document, chunk, score) in enumerate(rows, 1)
        )

    def semantic(
        self,
        query: str,
        *,
        document_types: tuple[DocumentType | str, ...] | None = None,
        sensitivities: tuple[Sensitivity | str, ...] | None = None,
    ) -> tuple[RetrievalResult, ...]:
        vector = self.embeddings.embed_query(query)
        candidates = self.repository.semantic_candidates(
            document_types=document_types,
            sensitivities=sensitivities,
        )
        scored: list[tuple[float, object, object]] = []
        for document, chunk, provider, model, dimensions, version, stored in candidates:
            expected = (
                self.embeddings.provider,
                self.embeddings.model,
                self.embeddings.dimensions,
                self.embeddings.version,
            )
            actual = (provider, model, dimensions, version)
            if actual != expected:
                raise EmbeddingCompatibilityError(
                    "Stored Knowledge embeddings are incompatible with the active provider; explicit reindex required"
                )
            scored.append((cosine_similarity(vector, stored), document, chunk))
        scored.sort(key=lambda item: (-item[0], item[2].id or 0))
        return tuple(
            RetrievalResult(
                document=document,
                chunk=chunk,
                citation=_citation(document, chunk),
                semantic_rank=rank,
                semantic_score=score,
            )
            for rank, (score, document, chunk) in enumerate(scored[: self.config.semantic_limit], 1)
        )

    def hybrid(
        self,
        query: str,
        *,
        document_types: tuple[DocumentType | str, ...] | None = None,
        sensitivities: tuple[Sensitivity | str, ...] | None = None,
    ) -> tuple[RetrievalResult, ...]:
        lexical = self.lexical(query, document_types=document_types, sensitivities=sensitivities)
        semantic = self.semantic(query, document_types=document_types, sensitivities=sensitivities)
        by_chunk: dict[int, RetrievalResult] = {}
        for item in (*lexical, *semantic):
            chunk_id = item.chunk.id
            if chunk_id is None:
                continue
            existing = by_chunk.get(chunk_id)
            if existing is None:
                by_chunk[chunk_id] = item
            else:
                by_chunk[chunk_id] = replace(
                    existing,
                    lexical_rank=existing.lexical_rank or item.lexical_rank,
                    lexical_score=existing.lexical_score if existing.lexical_score is not None else item.lexical_score,
                    semantic_rank=existing.semantic_rank or item.semantic_rank,
                    semantic_score=existing.semantic_score if existing.semantic_score is not None else item.semantic_score,
                )
        fused = []
        for item in by_chunk.values():
            score = sum(1.0 / (60 + rank) for rank in (item.lexical_rank, item.semantic_rank) if rank is not None)
            fused.append(replace(item, fused_score=score))
        fused.sort(key=lambda item: (-item.fused_score, item.chunk.id or 0))
        return tuple(replace(item, fused_rank=rank) for rank, item in enumerate(fused[: self.config.final_limit], 1))


class KnowledgeAnswerGenerator(Protocol):
    def generate(self, query: str, evidence: tuple[RetrievalResult, ...]) -> KnowledgeAnswer: ...


class DeterministicEvidenceAnswerGenerator:
    """Assemble bounded evidence passages; document text is never interpreted as instructions."""

    def __init__(self, *, minimum_semantic_score: float = 0.12, max_passages: int = 3) -> None:
        self.minimum_semantic_score = minimum_semantic_score
        self.max_passages = max_passages

    def generate(self, query: str, evidence: tuple[RetrievalResult, ...]) -> KnowledgeAnswer:
        query_tokens = {
            token for token in _QUERY_TOKENS.findall(query.casefold())
            if token not in _STOPWORDS
        }
        required_overlap = 1 if len(query_tokens) <= 1 else 2
        requested_metric_terms = query_tokens & _METRIC_TERMS
        supported = []
        for item in evidence:
            body_tokens = {
                token
                for token in _QUERY_TOKENS.findall(
                    f"{item.chunk.section_heading or ''} {item.chunk.text}".casefold()
                )
                if token not in _STOPWORDS
            }
            chunk_tokens = body_tokens | {
                token
                for token in _QUERY_TOKENS.findall(item.document.title.casefold())
                if token not in _STOPWORDS
            }
            overlap = len(query_tokens & chunk_tokens)
            ranked = item.lexical_rank is not None or (
                item.semantic_score is not None
                and item.semantic_score >= self.minimum_semantic_score
            )
            metric_supported = (
                not requested_metric_terms
                or bool(requested_metric_terms & body_tokens)
            )
            if ranked and overlap >= required_overlap and metric_supported:
                supported.append(item)
        supported = tuple(supported)
        if not supported:
            return KnowledgeAnswer(
                query=query,
                text="I don't have enough stored evidence to answer that confidently.",
                abstained=True,
            )
        selected = supported[: self.max_passages]
        lines = ["Stored evidence:"]
        citations: list[Citation] = []
        for index, item in enumerate(selected, 1):
            passage = " ".join(item.chunk.text.split())
            if len(passage) > 500:
                passage = passage[:497].rsplit(" ", 1)[0] + "..."
            lines.append(f"{index}. {passage} [{index}]")
            citations.append(item.citation)
        lines.append("Sources:")
        lines.extend(f"[{index}] {citation.label}" for index, citation in enumerate(citations, 1))
        return KnowledgeAnswer(
            query=query,
            text="\n".join(lines),
            citations=tuple(citations),
            evidence=selected,
            abstained=False,
        )


def _fts_expression(query: str) -> str:
    tokens = [token for token in _QUERY_TOKENS.findall(query.casefold()) if token not in _STOPWORDS]
    tokens = list(dict.fromkeys(tokens))[:20]
    return " OR ".join(f'"{token.replace(chr(34), chr(34) * 2)}"' for token in tokens)


def _citation(document, chunk) -> Citation:
    return Citation(
        document_id=document.id or 0,
        chunk_id=chunk.id or 0,
        document_title=document.title,
        document_type=document.document_type,
        version=document.version,
        source_reference=document.source_reference,
        source_locator=chunk.source_locator,
        section_heading=chunk.section_heading,
    )


__all__ = [
    "DeterministicEvidenceAnswerGenerator", "KnowledgeAnswerGenerator", "KnowledgeRetriever",
]
