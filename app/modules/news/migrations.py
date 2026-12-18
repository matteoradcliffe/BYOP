from __future__ import annotations

import sqlite3

from app.core.migrations import Migration


def _create_articles_schema(connection: sqlite3.Connection) -> None:
    """Create the exact historical news schema without rewriting existing data."""

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            story_id TEXT NOT NULL,
            headline TEXT NOT NULL,
            source TEXT NOT NULL,
            url TEXT NOT NULL,
            normalized_url TEXT NOT NULL UNIQUE,
            published_at TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            related_tickers TEXT NOT NULL DEFAULT '[]',
            related_topics TEXT NOT NULL DEFAULT '[]',
            category TEXT NOT NULL,
            importance INTEGER NOT NULL CHECK (importance BETWEEN 1 AND 5),
            summary TEXT NOT NULL,
            why_matters TEXT NOT NULL,
            processed INTEGER NOT NULL DEFAULT 1,
            alert_sent INTEGER NOT NULL DEFAULT 0,
            collected_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_articles_published_at
        ON articles(published_at)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_articles_story_id
        ON articles(story_id)
        """
    )


NEWS_BASELINE_MIGRATION = Migration(
    1, "existing_news_baseline", _create_articles_schema
)
NEWS_MIGRATIONS = (NEWS_BASELINE_MIGRATION,)


__all__ = ["NEWS_BASELINE_MIGRATION", "NEWS_MIGRATIONS"]
