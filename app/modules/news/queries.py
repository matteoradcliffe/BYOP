from __future__ import annotations

import re
from dataclasses import dataclass

from .config import Topic, WatchItem
from .database import NewsDatabase
from .models import Story


@dataclass(frozen=True, slots=True)
class NewsQueryResult:
    title: str
    stories: tuple[Story, ...]
    query: str = ""
    hours: int = 48


class NewsQueryService:
    """Read recent analyzed stories from SQLite without invoking live providers."""

    def __init__(
        self,
        database: NewsDatabase,
        watchlist: list[WatchItem],
        topics: list[Topic],
    ) -> None:
        self.database = database
        self.watchlist = tuple(watchlist)
        self.topics = tuple(topics)
        self.watch_symbols = {item.symbol for item in watchlist}
        self.portfolio_symbols = {
            item.symbol for item in watchlist if item.group == "current_investments"
        }
        self.topic_names = {topic.name for topic in topics}
        self.topic_categories = {
            topic.name: topic.category.casefold() for topic in topics
        }

    def recent(
        self,
        query: str | None = None,
        *,
        hours: int = 48,
        limit: int = 5,
    ) -> NewsQueryResult:
        normalized_query = " ".join((query or "").split()).strip()
        stories = self.database.relevant_stories(hours)
        if normalized_query:
            stories = [
                story
                for story in stories
                if self._matches_query(story, normalized_query)
            ]
        title = (
            f"Recent News — {normalized_query}"
            if normalized_query
            else "Recent Market & World News"
        )
        return NewsQueryResult(
            title=title,
            stories=tuple(stories[: self._validated_limit(limit)]),
            query=normalized_query,
            hours=hours,
        )

    def world(
        self, query: str | None = None, *, hours: int = 48, limit: int = 5
    ) -> NewsQueryResult:
        stories = self._section_stories("world", query, hours)
        return NewsQueryResult(
            title="World & International News",
            stories=tuple(stories[: self._validated_limit(limit)]),
            hours=hours,
        )

    def portfolio(
        self, query: str | None = None, *, hours: int = 48, limit: int = 2
    ) -> NewsQueryResult:
        stories = self._section_stories("portfolio", query, hours)
        return NewsQueryResult(
            title="Portfolio News",
            stories=tuple(stories[: self._validated_limit(limit)]),
            hours=hours,
        )

    def technology(
        self, query: str | None = None, *, hours: int = 48, limit: int = 5
    ) -> NewsQueryResult:
        stories = self._section_stories("technology", query, hours)
        return NewsQueryResult(
            title="Technology News",
            stories=tuple(stories[: self._validated_limit(limit)]),
            hours=hours,
        )

    def cybersecurity(
        self, query: str | None = None, *, hours: int = 48, limit: int = 5
    ) -> NewsQueryResult:
        stories = self._section_stories("cybersecurity", query, hours)
        return NewsQueryResult(
            title="Cybersecurity News",
            stories=tuple(stories[: self._validated_limit(limit)]),
            hours=hours,
        )

    def _section_stories(
        self, section: str, query: str | None, hours: int
    ) -> list[Story]:
        normalized_query = " ".join((query or "").split()).strip()
        stories = [
            story
            for story in self.database.relevant_stories(hours)
            if self._section(story) == section
        ]
        if normalized_query:
            stories = [
                story for story in stories if self._matches_query(story, normalized_query)
            ]
        return stories

    def _section(self, story: Story) -> str:
        if self._story_tickers(story) & self.portfolio_symbols:
            return "portfolio"
        categories = {
            article.category.casefold() for article in story.articles
        }
        topic_categories = {
            self.topic_categories.get(topic, "")
            for topic in self._story_topics(story)
        }
        if "cybersecurity" in categories or "cybersecurity" in topic_categories:
            return "cybersecurity"
        if "technology" in categories or "technology" in topic_categories:
            return "technology"
        return "world"

    def _matches_query(self, story: Story, query: str) -> bool:
        normalized = self._normalize(query)
        matched_symbols = {
            item.symbol
            for item in self.watchlist
            if normalized
            in {
                self._normalize(item.symbol),
                self._normalize(item.name),
                *(self._normalize(alias) for alias in item.aliases),
            }
        }
        if matched_symbols:
            return bool(self._story_tickers(story) & matched_symbols)

        matched_topics = {
            topic.name
            for topic in self.topics
            if normalized
            in {
                self._normalize(topic.name),
                *(self._normalize(keyword) for keyword in topic.keywords),
            }
        }
        if matched_topics:
            return bool(self._story_topics(story) & matched_topics)

        searchable = " ".join(
            [
                *(
                    f"{article.headline} {article.description} {article.summary} "
                    f"{article.why_matters} {article.source} {article.category}"
                    for article in story.articles
                ),
                *self._story_tickers(story),
                *self._story_topics(story),
            ]
        )
        normalized_searchable = self._normalize(searchable)
        tokens = normalized.split()
        return bool(tokens) and all(
            re.search(rf"(?<!\w){re.escape(token)}(?!\w)", normalized_searchable)
            for token in tokens
        )

    @staticmethod
    def _story_tickers(story: Story) -> set[str]:
        return {
            ticker
            for article in story.articles
            for ticker in article.related_tickers
        }

    @staticmethod
    def _story_topics(story: Story) -> set[str]:
        return {
            topic for article in story.articles for topic in article.related_topics
        }

    @staticmethod
    def _normalize(value: str) -> str:
        return " ".join(re.findall(r"[\w]+", value.casefold(), flags=re.UNICODE))

    @staticmethod
    def _validated_limit(limit: int) -> int:
        if limit < 1:
            raise ValueError("News result limit must be positive")
        return min(limit, 10)
