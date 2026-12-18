from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .analyzer import ArticleAnalyzer, apply_analysis
from .database import NewsDatabase
from .deduplicator import group_duplicates
from .discord import DiscordNotifier
from .models import Article, Story
from .sources.base import NewsSource


LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class PipelineResult:
    collected: int = 0
    new_articles: int = 0
    relevant_stories: int = 0
    duplicate_stories: int = 0
    alerts_sent: int = 0
    failures: list[str] = field(default_factory=list)
    stories: list[Story] = field(default_factory=list)


class NewsPipeline:
    def __init__(
        self,
        sources: list[NewsSource],
        analyzer: ArticleAnalyzer,
        database: NewsDatabase,
        notifier: DiscordNotifier,
        timezone_name: str,
    ) -> None:
        self.sources = sources
        self.analyzer = analyzer
        self.database = database
        self.notifier = notifier
        self.timezone_name = timezone_name

    def check_once(self, *, send_alerts: bool = True) -> PipelineResult:
        result = PipelineResult()
        self.analyzer.begin_cycle()
        collected: list[Article] = []
        for source in self.sources:
            try:
                articles = source.fetch()
                collected.extend(articles)
                LOGGER.info("%s returned %d article(s)", source.name, len(articles))
            except Exception as exc:
                message = f"{source.name}: {exc}"
                result.failures.append(message)
                LOGGER.warning("News source unavailable: %s", message)

        result.collected = len(collected)
        new_articles = [
            self.analyzer.tag(article)
            for article in collected
            if not self.database.has_processed_url(article.normalized_url)
        ]
        result.new_articles = len(new_articles)

        grouped_stories = group_duplicates(new_articles)
        result.duplicate_stories = sum(
            max(0, len(story.articles) - 1) for story in grouped_stories
        )
        for story in grouped_stories:
            existing_story_id = self.database.find_duplicate_story(story.primary)
            if existing_story_id:
                result.duplicate_stories += 1
                existing = self.database.story_articles(existing_story_id)
                if existing:
                    reference = existing[0]
                    for article in story.articles:
                        article.category = reference.category
                        article.importance = reference.importance
                        article.summary = reference.summary
                        article.why_matters = reference.why_matters
                        self.database.insert_article(article, existing_story_id)
                continue

            analysis = self.analyzer.analyze(story)
            apply_analysis(story, analysis)
            for article in story.articles:
                self.database.insert_article(article, story.story_id)

            if not analysis.relevant:
                continue
            result.relevant_stories += 1
            result.stories.append(story)
            if send_alerts and analysis.importance >= 4 and self.notifier.configured:
                try:
                    self.notifier.send_alert(story, self.timezone_name)
                    self.database.mark_story_alerted(story.story_id)
                    result.alerts_sent += 1
                except Exception as exc:
                    message = f"Discord: {exc}"
                    result.failures.append(message)
                    LOGGER.warning("Could not send Discord alert: %s", exc)
        return result
