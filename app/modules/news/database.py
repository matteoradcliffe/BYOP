from __future__ import annotations

import json
import sqlite3
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.core.database import SQLiteDatabase
from app.core.migrations import run_migrations

from .deduplicator import are_duplicates
from .migrations import NEWS_MIGRATIONS
from .models import Article, Story


class NewsDatabase(SQLiteDatabase):
    """SQLite repository for news-owned tables and queries."""

    def __init__(
        self,
        path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        super().__init__(path)
        self._clock = clock or (lambda: datetime.now(UTC))

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("News database clock must return a timezone-aware datetime")
        return value.astimezone(UTC)

    def initialize(self) -> None:
        run_migrations(self, NEWS_MIGRATIONS)

    def has_processed_url(self, normalized_url: str) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM articles WHERE normalized_url = ? AND processed = 1",
                (normalized_url,),
            ).fetchone()
        return row is not None

    def insert_article(
        self,
        article: Article,
        story_id: str,
        *,
        alert_sent: bool = False,
    ) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO articles (
                    story_id, headline, source, url, normalized_url, published_at,
                    description, related_tickers, related_topics, category,
                    importance, summary, why_matters, processed, alert_sent, collected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    story_id,
                    article.headline,
                    article.source,
                    article.url,
                    article.normalized_url,
                    article.published_at.isoformat(),
                    article.description,
                    json.dumps(article.related_tickers),
                    json.dumps(article.related_topics),
                    article.category,
                    article.importance,
                    article.summary,
                    article.why_matters,
                    int(alert_sent),
                    article.collected_at.isoformat(),
                ),
            )
            return cursor.rowcount == 1

    def mark_story_alerted(self, story_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE articles SET alert_sent = 1 WHERE story_id = ?", (story_id,)
            )

    def recent_articles(self, hours: int = 48) -> list[tuple[str, Article]]:
        since = self._now() - timedelta(hours=hours)
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM articles WHERE published_at >= ? ORDER BY published_at DESC",
                (since.isoformat(),),
            ).fetchall()
        return [(row["story_id"], self._row_to_article(row)) for row in rows]

    def latest_collected_at(self) -> datetime | None:
        """Return the newest successful local collection timestamp."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT MAX(collected_at) AS collected_at FROM articles"
            ).fetchone()
        value = row["collected_at"] if row is not None else None
        return datetime.fromisoformat(value) if value else None

    def find_duplicate_story(self, article: Article, hours: int = 48) -> str | None:
        for story_id, stored in self.recent_articles(hours):
            if are_duplicates(article, stored):
                return story_id
        return None

    def digest_articles(self, hours: int = 24) -> list[tuple[str, Article]]:
        since = self._now() - timedelta(hours=hours)
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM articles
                WHERE published_at >= ? AND importance >= 2
                ORDER BY importance DESC, published_at DESC
                """,
                (since.isoformat(),),
            ).fetchall()
        return [(row["story_id"], self._row_to_article(row)) for row in rows]

    def relevant_stories(
        self, hours: int = 48, *, min_importance: int = 2
    ) -> list[Story]:
        """Return distinct stored stories ranked by importance and freshness."""
        since = self._now() - timedelta(hours=hours)
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM articles
                WHERE published_at >= ? AND importance >= ?
                ORDER BY importance DESC, published_at DESC, id DESC
                """,
                (since.isoformat(), min_importance),
            ).fetchall()

        grouped: OrderedDict[str, list[Article]] = OrderedDict()
        for row in rows:
            grouped.setdefault(row["story_id"], []).append(self._row_to_article(row))
        stories = [
            Story(articles=articles, story_id=story_id)
            for story_id, articles in grouped.items()
        ]
        return sorted(
            stories,
            key=lambda story: (
                max(article.importance for article in story.articles),
                max(article.published_at for article in story.articles),
            ),
            reverse=True,
        )

    def story_articles(self, story_id: str) -> list[Article]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM articles WHERE story_id = ? ORDER BY published_at ASC",
                (story_id,),
            ).fetchall()
        return [self._row_to_article(row) for row in rows]

    @staticmethod
    def _row_to_article(row: sqlite3.Row) -> Article:
        return Article(
            headline=row["headline"],
            source=row["source"],
            url=row["url"],
            published_at=datetime.fromisoformat(row["published_at"]),
            description=row["description"],
            related_tickers=json.loads(row["related_tickers"]),
            related_topics=json.loads(row["related_topics"]),
            category=row["category"],
            importance=row["importance"],
            summary=row["summary"],
            why_matters=row["why_matters"],
            collected_at=datetime.fromisoformat(row["collected_at"]),
        )


# Compatibility alias for the original prototype's public class name.
Database = NewsDatabase
