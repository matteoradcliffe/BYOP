from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.commands import CommandResponse
from app.core.modules import MorningItem
from app.integrations.calendar import CalendarEvent, CalendarInfo, CalendarProviderStatus

from .calendar import SHPECalendarConflict, calendar_event_bounds


def render_calendar_events(
    events: Sequence[CalendarEvent],
    *,
    title: str,
    timezone_name: str,
) -> CommandResponse:
    header = f"**{_text(title, 100)}**"
    if not events:
        return CommandResponse((header, "No calendar events were found."))
    timezone = ZoneInfo(timezone_name)
    return CommandResponse(
        (
            header,
            "\n".join(_calendar_event_line(event, timezone) for event in events),
        )
    )


def render_calendar_calendars(
    calendars: Sequence[CalendarInfo],
    *,
    selected_calendar_ids: Sequence[str] = (),
) -> CommandResponse:
    header = "**Available Calendars**"
    if not calendars:
        return CommandResponse((header, "No accessible calendars were found."))
    selected = {value.strip() for value in selected_calendar_ids if value.strip()}
    use_primary = not selected or "primary" in selected
    lines = []
    for calendar in calendars:
        labels = []
        if calendar.primary:
            labels.append("primary")
        if (
            calendar.id in selected
            or (calendar.primary and use_primary)
            or calendar.selected
        ):
            labels.append("selected")
        suffix = f" ({', '.join(dict.fromkeys(labels))})" if labels else ""
        lines.append(
            f"- **{_text(calendar.name, 120)}**{suffix}\n"
            f"  ID: `{_code(calendar.id, 300)}`"
        )
    return CommandResponse((header, "\n".join(lines)))


def render_calendar_status(
    status: CalendarProviderStatus,
    *,
    enabled: bool = True,
    selected_calendar_count: int = 0,
) -> CommandResponse:
    lines = [
        f"Enabled: {'Yes' if enabled else 'No'}",
        f"Provider: {_text(status.provider, 80)}",
        (
            "Credentials configured: Yes"
            if status.credentials_configured
            else "Credentials configured: No"
        ),
        f"Authorized: {'Yes' if status.authorized else 'No'}",
        f"Selected calendars: {max(0, int(selected_calendar_count))}",
    ]
    if enabled and not status.credentials_configured:
        lines.append("Add the configured Google Desktop OAuth credentials file.")
    elif enabled and not status.authorized:
        lines.append("Run `python main.py calendar auth` to authorize Calendar.")
    return CommandResponse(("**Calendar Status**", "\n".join(lines)))


def render_calendar_authorization(
    status: CalendarProviderStatus,
) -> CommandResponse:
    if status.authorized:
        message = "Google Calendar authorization is ready."
    elif not status.credentials_configured:
        message = (
            "Google Calendar credentials are not configured. Add the Desktop OAuth "
            "credentials file, then run `python main.py calendar auth`."
        )
    else:
        message = (
            "Google Calendar is not authorized. Run "
            "`python main.py calendar auth` again."
        )
    return CommandResponse(("**Calendar Authorization**", message))


def calendar_event_morning_item(
    event: CalendarEvent,
    timezone_name: str,
) -> MorningItem:
    timezone = ZoneInfo(timezone_name)
    if event.all_day:
        when = "All day"
    else:
        start, _ = calendar_event_bounds(event, timezone)
        when = _clock(start.astimezone(timezone))
    detail_parts = []
    if event.location:
        detail_parts.append(_plain(event.location, 180))
    invitation_label = _invitation_label(event)
    if invitation_label:
        detail_parts.append(invitation_label)
    return MorningItem(
        title=f"{when} — {_plain(event.title, 160)}",
        detail=" · ".join(detail_parts),
        url=event.html_link or "",
    )


def append_shpe_calendar_conflicts(
    response: CommandResponse,
    conflicts: Sequence[SHPECalendarConflict],
    *,
    timezone_name: str,
) -> CommandResponse:
    actual = tuple(conflict for conflict in conflicts if conflict.calendar_events)
    if not actual:
        return response
    timezone = ZoneInfo(timezone_name)
    lines = []
    for conflict in actual:
        lines.append(f"- **{_text(conflict.shpe_event.name, 150)}**")
        for event in conflict.calendar_events[:3]:
            invitation_label = _invitation_label(event)
            qualifier = (
                f"Possible conflict ({invitation_label})"
                if invitation_label
                else "Conflict"
            )
            lines.append(
                f"  - ⚠ {qualifier}: {_text(event.title, 150)} — "
                f"{_conflict_when(event, timezone)}"
            )
        if len(conflict.calendar_events) > 3:
            lines.append(f"  - …and {len(conflict.calendar_events) - 3} more")
    return CommandResponse((*response.blocks, "**Calendar conflicts**\n" + "\n".join(lines)))


def _calendar_event_line(event: CalendarEvent, timezone: ZoneInfo) -> str:
    if event.all_day:
        start_date = event.start_date
        end_date = event.end_date_exclusive
        if start_date is None or end_date is None:
            raise ValueError("all-day events require date boundaries")
        when = f"{start_date.strftime('%a, %b %d')} · All day"
        if end_date > start_date + timedelta(days=1):
            final_date = end_date - timedelta(days=1)
            when = (
                f"{start_date.strftime('%a, %b %d')}–"
                f"{final_date.strftime('%a, %b %d')} · All day"
            )
    else:
        start, end = calendar_event_bounds(event, timezone)
        local_start = start.astimezone(timezone)
        local_end = end.astimezone(timezone)
        if local_start.date() == local_end.date():
            when = (
                f"{local_start.strftime('%a, %b %d')} · "
                f"{_clock(local_start)}–{_clock(local_end)}"
            )
        else:
            when = (
                f"{local_start.strftime('%a, %b %d')} {_clock(local_start)}–"
                f"{local_end.strftime('%a, %b %d')} {_clock(local_end)}"
            )
    details = []
    if event.location:
        details.append(_text(event.location, 120))
    calendar_label = event.calendar_name or event.calendar_id
    if calendar_label:
        details.append(_text(calendar_label, 100))
    invitation_label = _invitation_label(event)
    if invitation_label:
        details.append(invitation_label)
    suffix = f" — {' · '.join(details)}" if details else ""
    return f"- **{_text(event.title, 180)}** — {when}{suffix}"


def _conflict_when(event: CalendarEvent, timezone: ZoneInfo) -> str:
    if event.all_day:
        return "All day"
    start, end = calendar_event_bounds(event, timezone)
    local_start = start.astimezone(timezone)
    local_end = end.astimezone(timezone)
    if local_start.date() == local_end.date():
        return f"{_clock(local_start)}–{_clock(local_end)}"
    return (
        f"{local_start.strftime('%a')} {_clock(local_start)}–"
        f"{local_end.strftime('%a')} {_clock(local_end)}"
    )


def _clock(value: datetime) -> str:
    return value.strftime("%I:%M %p").lstrip("0")


def _status(event: CalendarEvent) -> str:
    value = getattr(event.status, "value", event.status)
    return str(value).strip().casefold()


def _invitation_response(event: CalendarEvent) -> str:
    response = getattr(event, "invitation_response", None)
    value = getattr(response, "value", response)
    return str(value).strip().casefold() if value is not None else ""


def _invitation_label(event: CalendarEvent) -> str:
    response = _invitation_response(event)
    if response == "needs_action":
        return "Response needed"
    if response == "tentative" or _status(event) == "tentative":
        return "Tentative"
    return ""


def _plain(value: str, limit: int) -> str:
    return " ".join(str(value).split())[:limit]


def _text(value: str, limit: int) -> str:
    return re.sub(r"([\\`*_~|\[\]])", r"\\\1", _plain(value, limit))


def _code(value: str, limit: int) -> str:
    return _plain(value, limit).replace("`", "'")


__all__ = [
    "append_shpe_calendar_conflicts",
    "calendar_event_morning_item",
    "render_calendar_authorization",
    "render_calendar_calendars",
    "render_calendar_events",
    "render_calendar_status",
]
