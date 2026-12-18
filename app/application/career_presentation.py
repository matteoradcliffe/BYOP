from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.commands import CommandResponse
from app.integrations.calendar import CalendarEvent

from .career_calendar import CareerInterviewConflict


def append_career_interview_conflicts(
    response: CommandResponse,
    conflicts: tuple[CareerInterviewConflict, ...],
    *,
    timezone_name: str,
) -> CommandResponse:
    if not conflicts:
        return response
    zone = ZoneInfo(timezone_name)
    blocks: list[str] = ["**Interview conflict warnings (read-only Calendar)**"]
    for conflict in conflicts[:10]:
        view = conflict.interview_view
        interview = view.interview
        start = interview.scheduled_at.astimezone(zone)
        heading = (
            f"**{_text(view.opportunity.company, 100)} - "
            f"{_text(view.opportunity.role_title, 130)}**\n"
            f"{_format_datetime(start)}"
        )
        events = "\n".join(
            f"- {_event_label(event, zone)}"
            for event in conflict.calendar_events[:5]
        )
        blocks.append(f"{heading}\nConflicts with:\n{events}")
    blocks.append(
        "Warnings use Calendar as read-only context; no event was created, changed, "
        "or rescheduled."
    )
    return CommandResponse((*response.blocks, "\n\n".join(blocks)))


def _event_label(event: CalendarEvent, zone: ZoneInfo) -> str:
    title = _text(event.title, 150)
    if event.all_day:
        return f"{title} - all day"
    assert event.starts_at is not None and event.ends_at is not None
    start = event.starts_at.astimezone(zone)
    end = event.ends_at.astimezone(zone)
    return (
        f"{title} - {start.strftime('%I:%M %p').lstrip('0')}-"
        f"{end.strftime('%I:%M %p').lstrip('0')}"
    )


def _format_datetime(value: datetime) -> str:
    return value.strftime("%a, %b %d at %I:%M %p").replace(" 0", " ")


def _text(value: object, limit: int) -> str:
    normalized = " ".join(str(value).split())
    if len(normalized) > limit:
        shortened = normalized[: max(1, limit - 3)]
        normalized = shortened.rsplit(" ", 1)[0] + "..."
    return re.sub(r"([\\`*_~|\[\]])", r"\\\1", normalized)


__all__ = ["append_career_interview_conflicts"]
