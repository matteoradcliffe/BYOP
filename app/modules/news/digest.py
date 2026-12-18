from __future__ import annotations

from collections import OrderedDict
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import WatchItem
from .database import NewsDatabase
from .models import Article


SECTION_NAMES = (
    "My investments",
    "SpaceX and possible investments",
    "World and geopolitical developments",
    "Technology and cybersecurity",
    "Stories worth learning more about",
)


def build_digest(
    database: NewsDatabase,
    watchlist: list[WatchItem],
    timezone_name: str,
    *,
    hours: int = 24,
    per_section: int = 3,
) -> str:
    timezone = ZoneInfo(timezone_name)
    current_symbols = {
        item.symbol for item in watchlist if item.group == "current_investments"
    }
    interested_symbols = {
        item.symbol for item in watchlist if item.group == "interested_investments"
    }
    grouped_rows: OrderedDict[str, Article] = OrderedDict()
    for story_id, article in database.digest_articles(hours):
        grouped_rows.setdefault(story_id, article)

    sections: dict[str, list[Article]] = {name: [] for name in SECTION_NAMES}
    for article in grouped_rows.values():
        tickers = set(article.related_tickers)
        topics = set(article.related_topics)
        if tickers & current_symbols:
            section = SECTION_NAMES[0]
        elif tickers & interested_symbols or "Space exploration" in topics:
            section = SECTION_NAMES[1]
        elif article.category in {"geopolitical", "market"}:
            section = SECTION_NAMES[2]
        elif article.category in {"technology", "cybersecurity"}:
            section = SECTION_NAMES[3]
        else:
            section = SECTION_NAMES[4]
        if len(sections[section]) < per_section:
            sections[section].append(article)

    now = datetime.now(timezone)
    lines = [
        f"**Daily Market & World News Digest — {now.strftime('%B %d, %Y')}**",
        f"Most useful stories collected in the last {hours} hours.",
    ]
    any_story = False
    for section in SECTION_NAMES:
        articles = sections[section]
        if not articles:
            continue
        any_story = True
        lines.extend(["", f"**{section}**"])
        for article in articles:
            published = (
                article.published_at.astimezone(timezone)
                .strftime("%I:%M %p %Z")
                .lstrip("0")
            )
            lines.append(
                f"• **{article.headline}** ({article.importance}/5, {published})\n"
                f"  {article.summary}\n"
                f"  Why it matters: {article.why_matters}\n"
                f"  {article.url}"
            )
    if not any_story:
        lines.extend(["", "No relevant stories were collected during this period."])
    lines.extend(["", "For research and education only — not investment advice."])
    return "\n".join(lines)
