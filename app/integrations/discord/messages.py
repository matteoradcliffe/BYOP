from __future__ import annotations

import re
import textwrap
from collections.abc import Iterable

from app.core.commands import CommandResponse


DISCORD_MESSAGE_LIMIT = 1900
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)


def pack_command_response(
    response: CommandResponse, *, limit: int = DISCORD_MESSAGE_LIMIT
) -> tuple[str, ...]:
    return pack_blocks(response.blocks, limit=limit)


def pack_blocks(
    blocks: Iterable[str], *, limit: int = DISCORD_MESSAGE_LIMIT
) -> tuple[str, ...]:
    if not 1 <= limit <= 2000:
        raise ValueError("Discord message limit must be between 1 and 2000")

    normalized: list[str] = []
    for block in blocks:
        value = block.strip()
        if not value:
            continue
        normalized.extend(_split_oversized_block(value, limit))

    messages: list[str] = []
    current = ""
    for block in normalized:
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            messages.append(current)
        current = block
    if current:
        messages.append(current)
    return tuple(messages)


def _split_oversized_block(block: str, limit: int) -> list[str]:
    if len(block) <= limit:
        return [block]

    pieces: list[str] = []
    current = ""
    for raw_line in block.splitlines() or [block]:
        line = raw_line.strip()
        if not line:
            continue
        line_parts = _split_line(line, limit)
        for part in line_parts:
            candidate = f"{current}\n{part}" if current else part
            if len(candidate) <= limit:
                current = candidate
            else:
                if current:
                    pieces.append(current)
                current = part
    if current:
        pieces.append(current)
    return pieces


def _split_line(line: str, limit: int) -> list[str]:
    if len(line) <= limit:
        return [line]
    if _URL_PATTERN.search(line):
        return ["Link omitted because it exceeds Discord's message limit."]
    wrapped = textwrap.wrap(
        line,
        width=limit,
        break_long_words=True,
        break_on_hyphens=False,
        replace_whitespace=False,
    )
    return wrapped or [line[:limit]]
