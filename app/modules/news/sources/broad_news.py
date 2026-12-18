from __future__ import annotations

from datetime import UTC, datetime, timedelta

import requests

from ..config import NewsSettings, Topic
from ..models import Article
from .base import NewsSource, SourceUnavailable


class BroadNewsSource(NewsSource):
    name = "NewsAPI"
    endpoint = "https://newsapi.org/v2/everything"

    def __init__(self, settings: NewsSettings, topics: list[Topic]) -> None:
        self.api_key = settings.broad_news_api_key
        self.timeout = settings.request_timeout_seconds
        self.topics = topics
        self.session = requests.Session()

    def fetch(self) -> list[Article]:
        if not self.api_key:
            raise SourceUnavailable("BROAD_NEWS_API_KEY is not configured")
        priority_terms = [
            "Federal Reserve",
            "semiconductors",
            "cybersecurity",
            "Russia Ukraine",
            "Israel Palestine",
            "China Taiwan",
            "artificial intelligence",
            "energy markets",
            "SpaceX",
        ]
        try:
            response = self.session.get(
                self.endpoint,
                params={
                    "q": " OR ".join(f'\"{term}\"' for term in priority_terms),
                    "from": (datetime.now(UTC) - timedelta(hours=30)).isoformat(),
                    "language": "en",
                    "sortBy": "publishedAt",
                    "pageSize": 100,
                    "apiKey": self.api_key,
                },
                timeout=self.timeout,
            )
            if response.status_code == 429:
                raise SourceUnavailable("NewsAPI rate limit reached")
            if not response.ok:
                raise SourceUnavailable(f"NewsAPI returned HTTP {response.status_code}")
            payload = response.json()
            if payload.get("status") == "error":
                raise SourceUnavailable(payload.get("message", "NewsAPI error"))
        except requests.RequestException as exc:
            raise SourceUnavailable(
                f"NewsAPI request failed ({type(exc).__name__})"
            ) from exc
        except ValueError as exc:
            raise SourceUnavailable("NewsAPI returned invalid data") from exc

        articles: list[Article] = []
        for item in payload.get("articles", []):
            if not item.get("title") or not item.get("url") or not item.get("publishedAt"):
                continue
            try:
                published = datetime.fromisoformat(
                    item["publishedAt"].replace("Z", "+00:00")
                )
            except ValueError:
                continue
            articles.append(
                Article(
                    headline=item["title"],
                    source=(item.get("source") or {}).get("name") or self.name,
                    url=item["url"],
                    published_at=published,
                    description=item.get("description") or item.get("content") or "",
                )
            )
        return articles
