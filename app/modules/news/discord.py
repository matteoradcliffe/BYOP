from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.integrations.discord.webhook import (
    DiscordWebhookClient,
    is_discord_webhook_url,
    is_safe_public_url,
)

from .models import Story, clean_text


CATEGORY_LABELS = {
    "company": "📈 Portfolio News",
    "possible-investment": "🔭 Possible-Investment News",
    "geopolitical": "🌍 World News",
    "cybersecurity": "🛡️ Cybersecurity",
    "technology": "💻 Technology",
    "market": "📊 Market News",
    "other": "📰 Important News",
}


def format_alert(story: Story, timezone_name: str = "America/Los_Angeles") -> str:
    article = story.primary
    category = article.category
    if article.importance == 5:
        label = "🚨 Breaking News"
    else:
        label = CATEGORY_LABELS.get(category, CATEGORY_LABELS["other"])

    related = article.related_tickers + article.related_topics
    published = article.published_at.astimezone(ZoneInfo(timezone_name))
    lines = [
        f"**{label}**",
        "",
        f"**Headline:** {article.headline}",
        f"**Related:** {', '.join(related) if related else 'General news'}",
        f"**Source:** {article.source} — {_format_time(published)}",
        f"**Importance:** {article.importance}/5",
        "",
        "**Summary:**",
        clean_text(article.summary or article.description),
        "",
        "**Why it matters:**",
        clean_text(article.why_matters),
        "",
    ]
    links = [
        (source, url) for source, url in story.source_links if is_safe_public_url(url)
    ]
    if links:
        lines.append(f"**Source:** {links[0][1]}")
        if len(links) > 1:
            lines.append(
                f"**Also covered by {len(links) - 1} additional source(s):** "
                + " | ".join(f"[{source}]({url})" for source, url in links[1:])
            )
    message = "\n".join(lines).strip()
    if len(message) <= 2000:
        return message
    return message[:1996].rstrip() + " …"


def _format_time(value: datetime) -> str:
    month_day = value.strftime("%b %d").replace(" 0", " ")
    clock = value.strftime("%I:%M %p").lstrip("0")
    return f"{month_day}, {clock} {value.tzname() or ''}".strip()


class DiscordNotifier(DiscordWebhookClient):
    """News-specific formatting on top of the shared webhook transport."""

    def send_alert(self, story: Story, timezone_name: str) -> bool:
        return self.send_message(format_alert(story, timezone_name))


__all__ = [
    "DiscordNotifier",
    "format_alert",
    "is_discord_webhook_url",
    "is_safe_public_url",
]
