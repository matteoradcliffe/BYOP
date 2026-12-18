from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol


_TOKENS = re.compile(r"[a-z0-9+#.-]{2,}")


class EmbeddingProvider(Protocol):
    provider: str
    model: str
    version: str

    @property
    def dimensions(self) -> int: ...

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class DeterministicLocalEmbeddingProvider:
    """Zero-download lexical hash vectors for offline tests and fallback only."""

    provider = "deterministic-local"
    model = "lexical-hash-v1"
    version = "1"

    def __init__(self, dimensions: int = 64) -> None:
        if isinstance(dimensions, bool) or not isinstance(dimensions, int) or dimensions < 8:
            raise ValueError("embedding dimensions must be an integer of at least 8")
        self._dimensions = dimensions

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for token in _TOKENS.findall(text.casefold()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            slot = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[slot] += sign
        magnitude = math.sqrt(sum(value * value for value in vector))
        return vector if magnitude == 0.0 else [value / magnitude for value in vector]


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise EmbeddingCompatibilityError(
            f"Embedding dimensions differ: {len(left)} != {len(right)}; reindex required"
        )
    if not left:
        raise EmbeddingCompatibilityError("Embedding vectors cannot be empty")
    return sum(a * b for a, b in zip(left, right, strict=True))


class EmbeddingCompatibilityError(RuntimeError):
    """Stored and query embedding metadata cannot be compared safely."""


__all__ = [
    "DeterministicLocalEmbeddingProvider", "EmbeddingCompatibilityError",
    "EmbeddingProvider", "cosine_similarity",
]
