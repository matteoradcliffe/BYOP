"""A dated, source-linked briefing written by the scheduled Codex task."""
from __future__ import annotations

import json
import html
import re
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit


def validate_briefing(payload: dict, now: datetime, *, compact: bool = False) -> str:
    generated = datetime.fromisoformat(payload["generated_at"])
    if generated.tzinfo is None or now.tzinfo is None:
        raise ValueError("Briefing timestamps must include a timezone")
    if not timedelta(minutes=-5) <= now - generated <= timedelta(hours=20):
        raise ValueError("Briefing is stale or future-dated")
    if generated.astimezone(now.tzinfo).date() != now.date():
        raise ValueError("Briefing is not from today")
    overview = _text(payload["overview"], 900)
    items = payload["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= 6:
        raise ValueError("Include one to six substantive news items")
    blocks = [overview]
    for item in items:
        sources = item["sources"]
        if not isinstance(sources, list) or not 1 <= len(sources) <= 3:
            raise ValueError("Every news item needs sources")
        links = []
        for source in sources:
            url = _text(source["url"], 1000)
            if urlsplit(url).scheme not in {"https", "http"} or not urlsplit(url).netloc:
                raise ValueError("News sources must be web links")
            if any(char in url for char in " <>\n\r"):
                raise ValueError("Invalid news source URL")
            label = _text(source["name"], 80).replace("[", "").replace("]", "")
            links.append(f"[{label}]({url.replace(')', '%29')})")
        daily_summary = _text(item.get('daily_summary', item['summary']), 800)
        daily_outlook = _text(item.get('daily_outlook', item['outlook']), 650)
        if compact:
            blocks.append(
                f"- **{_text(item['title'], 150)}** — {daily_summary}\n"
                f"  **Watch:** {daily_outlook}\n"
                f"  {', '.join(links)}"
            )
            continue
        blocks.append(
            f"- **{_text(item['title'], 150)}**\n"
            f"  {_text(item['summary'], 800)}\n"
            f"  **Why it matters:** {_text(item['why_it_matters'], 500)}\n"
            f"  **My take / what to watch:** {_text(item['outlook'], 650)}\n"
            f"  Sources: {', '.join(links)}"
        )
    coverage = _text(payload["coverage_note"], 600)
    blocks.append(f"*{coverage} Updated {generated.astimezone(now.tzinfo).strftime('%I:%M %p').lstrip('0')}.*")
    result = "\n\n".join(blocks)
    if len(result) > 7500:
        raise ValueError("Keep the complete briefing under 7,500 characters")
    return result


def _text(value: object, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("Briefing text is missing or too long")
    return " ".join(html.unescape(value).split())


def read_edition(path: Path, now: datetime, *, title: str, query=None, watchlist=()):
    from app.core.commands import CommandResponse
    header = f"**{title} — {now.strftime('%B %d, %Y')}**"
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        validate_briefing(payload, now)
        if query and query.strip():
            normalized = query.strip().casefold()
            symbols = {w.symbol.casefold() for w in watchlist if normalized in {
                w.symbol.casefold(), w.name.casefold(), *(a.casefold() for a in w.aliases)
            }}
            selected = [item for item in payload['items'] if (
                symbols & {ticker.casefold() for ticker in item.get('tickers', [])}
                if symbols else re.search(r'(?<!\w)' + re.escape(normalized) + r'(?!\w)', item['title'].casefold())
            )]
            if not selected:
                return CommandResponse((header, "No verified update for that investment in today's edition. Use `/portfolio` for the full watchlist briefing."))
            payload = dict(payload, items=selected, overview="Updates matching your investment query.")
        text = validate_briefing(payload, now, compact=True)
        paragraphs = text.split("\n\n")
        return CommandResponse((header + "\n" + paragraphs[0], *paragraphs[1:]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return CommandResponse((header, "Today's researched briefing is not ready yet. It updates with the scheduled news research; raw article excerpts are not substituted."))


def read_briefing(path: Path, now: datetime, *, compact: bool = False) -> str | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        validate_briefing(payload, now)
        return validate_briefing(payload, now, compact=compact)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def publish_briefing(path: Path, payload: dict, now: datetime) -> None:
    validate_briefing(payload, now)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
