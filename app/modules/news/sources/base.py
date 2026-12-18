from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import Article


class SourceUnavailable(RuntimeError):
    """Raised for an expected provider, configuration, or network failure."""


class NewsSource(ABC):
    name = "news source"

    @abstractmethod
    def fetch(self) -> list[Article]:
        """Return recent articles or raise SourceUnavailable."""
