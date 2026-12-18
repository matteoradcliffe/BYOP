from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.core.config import PROJECT_ROOT, load_yaml


@dataclass(frozen=True, slots=True)
class KnowledgeConfig:
    max_file_size_bytes: int = 10 * 1024 * 1024
    target_chars: int = 1500
    overlap_chars: int = 200
    lexical_limit: int = 10
    semantic_limit: int = 10
    final_limit: int = 5
    minimum_semantic_score: float = 0.12
    default_sensitivity: str = "personal"
    embedding_dimensions: int = 64

    def __post_init__(self) -> None:
        for name in ("max_file_size_bytes", "target_chars", "lexical_limit", "semantic_limit", "final_limit", "embedding_dimensions"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"knowledge {name} must be a positive integer")
        if isinstance(self.overlap_chars, bool) or not isinstance(self.overlap_chars, int) or self.overlap_chars < 0:
            raise ValueError("knowledge overlap_chars must be nonnegative")
        if self.overlap_chars >= self.target_chars:
            raise ValueError("knowledge overlap_chars must be smaller than target_chars")
        if self.target_chars < 100:
            raise ValueError("knowledge target_chars must be at least 100")
        if self.embedding_dimensions < 8:
            raise ValueError("knowledge embedding_dimensions must be at least 8")
        if self.final_limit > max(self.lexical_limit, self.semantic_limit):
            raise ValueError("knowledge final_limit exceeds candidate limits")
        if not 0.0 <= float(self.minimum_semantic_score) <= 1.0:
            raise ValueError("knowledge minimum_semantic_score must be from 0 to 1")
        if self.default_sensitivity not in {"normal", "personal", "sensitive"}:
            raise ValueError("knowledge default_sensitivity is invalid")


def load_knowledge_config(path: Path | None = None) -> KnowledgeConfig:
    raw = load_yaml(path or PROJECT_ROOT / "config" / "knowledge.yaml")
    root = raw.get("knowledge", {})
    if not isinstance(root, dict):
        raise ValueError("The knowledge configuration must be a mapping")
    ingestion = _mapping(root, "ingestion")
    chunking = _mapping(root, "chunking")
    retrieval = _mapping(root, "retrieval")
    evidence = _mapping(root, "evidence")
    privacy = _mapping(root, "privacy")
    embeddings = _mapping(root, "embeddings")
    max_mb = ingestion.get("max_file_size_mb", 10)
    if isinstance(max_mb, bool) or not isinstance(max_mb, int) or max_mb < 1:
        raise ValueError("knowledge ingestion.max_file_size_mb must be positive")
    return KnowledgeConfig(
        max_file_size_bytes=max_mb * 1024 * 1024,
        target_chars=chunking.get("target_chars", 1500),
        overlap_chars=chunking.get("overlap_chars", 200),
        lexical_limit=retrieval.get("lexical_limit", 10),
        semantic_limit=retrieval.get("semantic_limit", 10),
        final_limit=retrieval.get("final_limit", 5),
        minimum_semantic_score=float(evidence.get("minimum_semantic_score", 0.12)),
        default_sensitivity=str(privacy.get("default_sensitivity", "personal")).strip().casefold(),
        embedding_dimensions=embeddings.get("dimensions", 64),
    )


def _mapping(root: dict[str, object], key: str) -> dict[str, object]:
    value = root.get(key, {})
    if not isinstance(value, dict):
        raise ValueError(f"knowledge.{key} must be a mapping")
    return value


__all__ = ["KnowledgeConfig", "load_knowledge_config"]
