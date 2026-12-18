from __future__ import annotations

from app.core.modules import MorningItem, MorningSection

from .models import Story
from .queries import NewsQueryService


class NewsMorningContributor:
    name = "news"
    title = "Market & World News"
    priority = 10

    def __init__(self, service: NewsQueryService, *, hours: int = 48) -> None:
        self.service = service
        self.hours = hours

    def build_morning_section(self) -> MorningSection:
        portfolio = self.service.portfolio(hours=self.hours, limit=2)
        world = self.service.world(hours=self.hours, limit=3)

        items: list[MorningItem] = []
        seen: set[str] = set()
        for label, stories in (
            ("Portfolio", portfolio.stories),
            ("World", world.stories),
        ):
            for story in stories:
                if story.story_id in seen:
                    continue
                seen.add(story.story_id)
                items.append(self._item(label, story))

        if not items:
            return MorningSection(
                module=self.name,
                title=self.title,
                summary=(
                    "No relevant stored market or world news was found in the "
                    f"last {self.hours} hours."
                ),
                priority=self.priority,
                status="empty",
            )
        return MorningSection(
            module=self.name,
            title=self.title,
            items=tuple(items),
            priority=self.priority,
        )

    @staticmethod
    def _item(label: str, story: Story) -> MorningItem:
        article = story.primary
        related = article.related_tickers + article.related_topics
        detail = (
            f"{article.importance}/5 · {', '.join(related) or 'General news'} · "
            f"{article.summary or article.description} · Source: {article.source}"
        )
        return MorningItem(
            title=f"{label}: {article.headline}",
            detail=detail,
            url=article.url,
        )
