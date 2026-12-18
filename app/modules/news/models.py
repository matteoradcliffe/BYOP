from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


TRACKING_PARAMETERS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "source",
}


def clean_text(value: str) -> str:
    """Convert publisher HTML snippets into readable plain text."""
    # Preserve suspicious markup as literal text so the template auto-escapes
    # it visibly instead of silently dropping the value.
    if re.search(r"<\s*/?script\b", value or "", flags=re.I):
        return " ".join((value or "").split()).strip()
    text = html.unescape(value or "")
    text = re.sub(r"<(?:br|/p|/div|/li|/h[1-6])\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return " ".join(text.split()).strip()


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def normalize_url(url: str) -> str:
    """Remove common tracking noise without changing an article's identity."""
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if parts.port:
            host = f"{host}:{parts.port}"
        query = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if not key.lower().startswith("utm_")
            and key.lower() not in TRACKING_PARAMETERS
        ]
        path = re.sub(r"/{2,}", "/", parts.path).rstrip("/") or "/"
        return urlunsplit(((parts.scheme or "https").lower(), host, path, urlencode(query), ""))
    except ValueError:
        return url.strip()


@dataclass(slots=True)
class Article:
    headline: str
    source: str
    url: str
    published_at: datetime
    description: str = ""
    related_tickers: list[str] = field(default_factory=list)
    related_topics: list[str] = field(default_factory=list)
    category: str = "other"
    importance: int = 1
    summary: str = ""
    why_matters: str = ""
    collected_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        self.headline = " ".join(self.headline.split()).strip()
        self.source = " ".join(self.source.split()).strip() or "Unknown source"
        self.url = self.url.strip()
        self.published_at = ensure_utc(self.published_at)
        self.collected_at = ensure_utc(self.collected_at)
        self.related_tickers = sorted(set(self.related_tickers))
        self.related_topics = sorted(set(self.related_topics))
        if not self.headline:
            raise ValueError("Article headline cannot be empty")
        if not 1 <= self.importance <= 5:
            raise ValueError("Importance must be between 1 and 5")

    @property
    def normalized_url(self) -> str:
        return normalize_url(self.url)


@dataclass(slots=True)
class Analysis:
    category: str
    importance: int
    summary: str
    why_matters: str
    related_tickers: list[str] = field(default_factory=list)
    related_topics: list[str] = field(default_factory=list)
    relevant: bool = True

    def __post_init__(self) -> None:
        if not 1 <= self.importance <= 5:
            raise ValueError("Importance must be between 1 and 5")
        if not self.summary.strip():
            raise ValueError("Analysis summary cannot be empty")
        if not self.why_matters.strip():
            raise ValueError("Analysis why_matters cannot be empty")


@dataclass(slots=True)
class Story:
    articles: list[Article]
    story_id: str = ""

    def __post_init__(self) -> None:
        if not self.articles:
            raise ValueError("A story must contain at least one article")
        if not self.story_id:
            seed = f"{self.articles[0].headline}|{self.articles[0].published_at.date()}"
            self.story_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]

    @property
    def primary(self) -> Article:
        return max(
            self.articles,
            key=lambda article: (bool(article.description), article.published_at),
        )

    @property
    def source_links(self) -> list[tuple[str, str]]:
        seen: set[str] = set()
        links: list[tuple[str, str]] = []
        for article in sorted(self.articles, key=lambda item: item.published_at):
            if article.normalized_url in seen:
                continue
            seen.add(article.normalized_url)
            links.append((article.source, article.url))
        return links[:3]
