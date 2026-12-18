from __future__ import annotations

from .analyzer import ArticleAnalyzer
from .collector import NewsPipeline
from .config import NewsSettings, Topic, WatchItem
from .database import NewsDatabase
from .discord import DiscordNotifier
from .sources import BroadNewsSource, FinancialNewsSource, RSSNewsSource, SECFilingsSource
from .sources.base import NewsSource


def create_sources(
    settings: NewsSettings, watchlist: list[WatchItem], topics: list[Topic]
) -> list[NewsSource]:
    if settings.offline:
        return []
    return [
        FinancialNewsSource(settings, watchlist),
        BroadNewsSource(settings, topics),
        RSSNewsSource(settings),
        SECFilingsSource(settings, watchlist),
    ]


def create_pipeline(
    settings: NewsSettings,
    watchlist: list[WatchItem],
    topics: list[Topic],
    sources: list[NewsSource] | None = None,
) -> tuple[NewsPipeline, NewsDatabase, DiscordNotifier]:
    database = NewsDatabase(settings.database_path)
    database.initialize()
    notifier = DiscordNotifier(
        "" if settings.offline else settings.discord_webhook_url,
        settings.request_timeout_seconds,
    )
    pipeline = NewsPipeline(
        sources=sources if sources is not None else create_sources(settings, watchlist, topics),
        analyzer=ArticleAnalyzer(settings, watchlist, topics),
        database=database,
        notifier=notifier,
        timezone_name=settings.timezone,
    )
    return pipeline, database, notifier
