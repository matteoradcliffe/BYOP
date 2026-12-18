"""Format every slash-command reply and daily report at section boundaries."""
from io import BytesIO
import re

import discord

from app.core.commands import CommandResponse

_HEADING = re.compile(r"^(?:\*\*[^\n]+\*\*|#{1,6} .+)$")


def _sections(report: CommandResponse, text: str | None = None) -> list[str]:
    """Keep headed sections intact, including their paragraphs and list items.

    Blocks are application formatting units, not necessarily whole sections:
    news stories and their sources, for example, can occupy separate blocks.
    """
    sections: list[str] = []
    current: list[str] = []
    headed = False
    for paragraph in re.split(r"\n\s*\n", report.as_text() if text is None else text):
        for line in paragraph.splitlines():
            if _HEADING.fullmatch(line):
                # A report title immediately followed by a section heading stays
                # with that first section instead of becoming an empty card.
                if current and not all(_HEADING.fullmatch(item) for item in current):
                    sections.append("\n".join(current).strip())
                    current = []
                current.append(line)
                headed = True
            else:
                current.append(line)
        if not headed:
            sections.append("\n".join(current).strip())
            current = []
        elif current and not _HEADING.fullmatch(current[-1]):
            current.append("")
    if current:
        sections.append("\n".join(current).strip())
    return [section for section in sections if section]


def daily_message_payload(report: CommandResponse) -> dict:
    text = report.as_text()
    # The automatic daily report already has slash-command links in its
    # headings. Drop the trailing navigation footer when it is the small amount
    # that pushes an otherwise complete report over Discord's 6,000-character
    # combined embed limit. The full `/daily` command remains unchanged.
    if report.single_message and len(text) > 6000:
        text = text.replace(
            "Details: `/portfolio` · News about your investments.\nMore tech, product launches and world news: `/world`.",
            "",
        ).rstrip()
    sections = _sections(report, text)
    if not report.single_message or len(text) <= 6000:
        if len(text) <= 6000 and all(len(section) <= 4096 for section in sections):
            descriptions: list[str] = []
            current = ""
            for section in sections:
                candidate = f"{current}\n\n{section}" if current else section
                if len(candidate) > 4096:
                    descriptions.append(current)
                    current = section
                else:
                    current = candidate
            if current:
                descriptions.append(current)
            return {"embeds": [discord.Embed(description=part, color=0x5865F2) for part in descriptions]}
        return {
            "content": "Your full report is attached to keep its sections intact within Discord's display limits.",
            "file": discord.File(BytesIO(text.encode("utf-8")), filename="personal-ops-report.md"),
        }
    if any(len(section) > 4096 for section in sections):
        return {
            "content": "Your full report is attached to keep its sections intact within Discord's display limits.",
            "file": discord.File(BytesIO(text.encode("utf-8")), filename="personal-ops-report.md"),
        }
    embed_parts: list[str] = []
    for section in sections:
        if len(section) <= 4096:
            embed_parts.append(section)
            continue
        # Preserve the complete section when it is unusually large by splitting
        # at line boundaries where possible; each part remains a valid embed.
        current = ""
        for line in section.splitlines(True):
            if current and len(current) + len(line) > 4096:
                embed_parts.append(current.rstrip())
                current = ""
            current += line
        if current:
            embed_parts.append(current.rstrip())
    messages: list[dict] = []
    current_embeds: list[discord.Embed] = []
    current_length = 0
    for part in embed_parts:
        if current_embeds and (current_length + len(part) > 6000 or len(current_embeds) >= 10):
            messages.append({"embeds": current_embeds})
            current_embeds, current_length = [], 0
        current_embeds.append(discord.Embed(description=part, color=0x5865F2))
        current_length += len(part)
    if current_embeds:
        messages.append({"embeds": current_embeds})
    if len(messages) == 1:
        return messages[0]
    return {"messages": messages}
    # A single section over Discord's per-embed limit cannot be safely split at
    # an arbitrary character without damaging links or list structure.
    return {
        "content": "Your full report is attached to keep its sections intact within Discord's display limits.",
        "file": discord.File(BytesIO(text.encode("utf-8")), filename="personal-ops-report.md"),
    }
