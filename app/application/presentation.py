from __future__ import annotations

import re
from urllib.parse import quote, urlsplit, urlunsplit

from app.core.commands import CommandResponse
from app.core.morning import MorningReport
from app.core.modules import MorningItem, MorningSection
from app.core.urls import is_safe_public_url
from app.modules.news.models import Story, clean_text
from app.modules.news.queries import NewsQueryResult


def render_news_result(result: NewsQueryResult) -> CommandResponse:
    header = f"**{_markdown(result.title)}**"
    if not result.stories:
        if result.query:
            message = (
                f"No recent stored stories matched **{_markdown(result.query)}** "
                f"in the last {result.hours} hours."
            )
        else:
            message = (
                f"No relevant stored news was found in the last {result.hours} hours."
            )
        return CommandResponse((header, message))

    blocks = [header]
    blocks.extend(
        _render_story(story, position)
        for position, story in enumerate(result.stories, start=1)
    )
    return CommandResponse(tuple(blocks))


def render_morning_report(report: MorningReport) -> CommandResponse:
    header = f"**Good morning — {report.generated_at.strftime('%B %d, %Y')}**"
    if not report.sections:
        return CommandResponse((header, "No morning updates are available right now."))

    blocks = [header]
    for section in report.sections:
        blocks.append(_render_morning_section(section))
    return CommandResponse(tuple(blocks))


def _render_story(story: Story, position: int) -> str:
    article = story.primary
    headline = _markdown(_shorten(article.headline, 180))
    related = _markdown(
        _shorten(
            ", ".join(article.related_tickers + article.related_topics)
            or "General news",
            180,
        )
    )
    explanation = _markdown(
        _shorten(clean_text(article.summary or article.description or article.why_matters), 280)
    )
    source = _markdown(_shorten(article.source, 100))
    link = _public_link(article.url)
    source_line = f"Source: [{source}]({link})" if link else f"Source: {source} (link unavailable)"
    return (
        f"**{position}. {headline}** — **{article.importance}/5**\n"
        f"Related: {related}\n"
        f"{explanation}\n"
        f"{source_line}"
    )


def _render_morning_section(section: MorningSection) -> str:
    title = _markdown(_shorten(section.title, 120))
    lines = [f"**{title}**"]
    if section.summary.strip():
        lines.append(_markdown(_shorten(section.summary, 600)))
    for item in section.items:
        if item.empty:
            continue
        lines.append(_render_morning_item(item))
    return "\n".join(lines)


def _render_morning_item(item: MorningItem) -> str:
    title = _markdown(_shorten(item.title, 180))
    detail = _markdown(_shorten(item.detail, 520))
    lines = [f"• **{title}**"]
    if detail:
        lines.append(f"  {detail}")
    link = _public_link(item.url)
    if link:
        lines.append(f"  {link}")
    elif item.url.strip():
        lines.append("  Link unavailable")
    return "\n".join(lines)


def _shorten(value: str, limit: int) -> str:
    normalized = " ".join(value.split())
    if len(normalized) <= limit:
        return normalized
    shortened = normalized[: max(1, limit - 2)].rsplit(" ", 1)[0].rstrip()
    if not shortened:
        shortened = normalized[: max(1, limit - 2)].rstrip()
    return shortened + " …"


def _markdown(value: str) -> str:
    return re.sub(r"([\\`*_~|\[\]])", r"\\\1", value)


def _public_link(value: str) -> str:
    candidate = value.strip()
    if len(candidate) > 900 or not is_safe_public_url(candidate):
        return ""
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return ""
    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            quote(parsed.path, safe="/:@!$&'*+,;=%-._~"),
            quote(parsed.query, safe="=&?/:@!$'*+,;%-._~"),
            quote(parsed.fragment, safe="=&?/:@!$'*+,;%-._~"),
        )
    )
