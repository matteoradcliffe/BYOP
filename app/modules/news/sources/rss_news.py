from __future__ import annotations

import calendar
import html
import logging
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import feedparser
import requests

from ..config import NewsSettings
from ..models import Article
from .base import NewsSource, SourceUnavailable


LOGGER = logging.getLogger(__name__)

DEFAULT_FEEDS = {
    "BBC World": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "NPR World": "https://feeds.npr.org/1004/rss.xml",
    "CISA Advisories": "https://www.cisa.gov/cybersecurity-advisories/all.xml",
    "NASA": "https://www.nasa.gov/news-release/feed/",
    "Federal Reserve": "https://www.federalreserve.gov/feeds/press_all.xml",
    "TechCrunch": "https://techcrunch.com/feed/",
    "Ars Technica": "https://feeds.arstechnica.com/arstechnica/index",
    "The Verge": "https://www.theverge.com/rss/index.xml",
}


class RSSNewsSource(NewsSource):
    name = "RSS feeds"

    def __init__(
        self,
        settings: NewsSettings,
        feeds: dict[str, str] | None = None,
        lookback_hours: int = 36,
    ) -> None:
        self.feeds = feeds or DEFAULT_FEEDS
        self.timeout = settings.request_timeout_seconds
        self.lookback_hours = lookback_hours
        self.session = requests.Session()

    def fetch(self) -> list[Article]:
        cutoff = datetime.now(UTC) - timedelta(hours=self.lookback_hours)
        articles: list[Article] = []
        errors: list[str] = []
        for source_name, url in self.feeds.items():
            try:
                response = self.session.get(
                    url,
                    headers={"User-Agent": "PersonalOpsBase/0.1"},
                    timeout=self.timeout,
                )
                response.raise_for_status()
                feed = feedparser.parse(response.content)
                if feed.bozo and not feed.entries:
                    raise ValueError(str(feed.bozo_exception))
                for entry in feed.entries:
                    published = self._published_at(entry)
                    if published < cutoff:
                        continue
                    headline = entry.get("title", "").strip()
                    link = entry.get("link", "").strip()
                    if not headline or not link:
                        continue
                    articles.append(
                        Article(
                            headline=headline,
                            source=source_name,
                            url=link,
                            published_at=published,
                            description=self._clean_html(entry.get("summary", "")),
                        )
                    )
            except (requests.RequestException, ValueError) as exc:
                errors.append(f"{source_name}: {exc}")
                LOGGER.warning("RSS feed unavailable (%s): %s", source_name, exc)
        if not articles and errors:
            raise SourceUnavailable("; ".join(errors))
        return articles

    @staticmethod
    def _clean_html(value: str) -> str:
        without_tags = re.sub(r"<[^>]+>", " ", value or "")
        return " ".join(html.unescape(without_tags).split())

    @staticmethod
    def _published_at(entry: feedparser.FeedParserDict) -> datetime:
        parsed = entry.get("published_parsed") or entry.get("updated_parsed")
        if parsed:
            return datetime.fromtimestamp(calendar.timegm(parsed), UTC)
        raw = entry.get("published") or entry.get("updated")
        if raw:
            try:
                value = parsedate_to_datetime(raw)
                return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
            except (TypeError, ValueError):
                pass
        return datetime.now(UTC)
