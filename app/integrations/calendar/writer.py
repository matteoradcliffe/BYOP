"""Provider-neutral contracts for editing calendar events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
import re
from typing import Protocol

from .models import CalendarInfo
from .reader import CalendarStatusProvider


_EMAIL = re.compile(r"[^\s@,;<>\x00-\x1f\x7f]+@[^\s@,;<>\x00-\x1f\x7f]+")
_RECURRENCE = re.compile(r"(?:RRULE|RDATE|EXRULE|EXDATE)(?:;[^:\x00-\x1f]+)?:[^\x00-\x20]+")


@dataclass(frozen=True, slots=True)
class CalendarEventDraft:
    title: str
    start: date | datetime
    end: date | datetime
    description: str = ""
    location: str = ""
    attendees: tuple[str, ...] = ()
    reminder_minutes: int | None = None
    recurrence: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        timed = isinstance(self.start, datetime)
        if not isinstance(self.start, date) or not isinstance(self.end, date) or timed != isinstance(self.end, datetime):
            raise ValueError("Use an all-day date or a date and time for both ends of the event.")
        start, end = self.start, self.end
        if isinstance(start, datetime) and isinstance(end, datetime):
            if start.utcoffset() is None or end.utcoffset() is None:
                raise ValueError("Choose a timezone for the event times.")
            start, end = start.astimezone(UTC), end.astimezone(UTC)
        if end <= start:
            raise ValueError("The event must end after it starts.")

        for name, limit in (("title", 1024), ("description", 16000), ("location", 1024)):
            value = getattr(self, name)
            if not isinstance(value, str) or len(value) > limit or "\x00" in value:
                raise ValueError(f"Enter a valid event {name}.")
            object.__setattr__(self, name, value.strip())
        if not self.title:
            raise ValueError("Enter an event title.")
        if len(self.attendees) > 200 or any(
            not isinstance(email, str) or len(email) > 254 or not _EMAIL.fullmatch(email.strip())
            for email in self.attendees
        ):
            raise ValueError("Enter valid email addresses for the event guests (up to 200).")
        attendees: dict[str, str] = {}
        for email in self.attendees:
            normalized = email.strip()
            attendees.setdefault(normalized.casefold(), normalized)
        object.__setattr__(self, "attendees", tuple(attendees.values()))
        reminder = self.reminder_minutes
        if reminder is not None and (type(reminder) is not int or not -1 <= reminder <= 40320):
            raise ValueError("Choose a reminder between zero minutes and four weeks, or use the calendar default.")
        if len(self.recurrence) > 32 or any(
            not isinstance(rule, str) or len(rule) > 2048 or not _RECURRENCE.fullmatch(rule)
            for rule in self.recurrence
        ):
            raise ValueError("Enter valid repetition rules for the event.")
        object.__setattr__(self, "recurrence", tuple(self.recurrence))


@dataclass(frozen=True, slots=True)
class EditableCalendarEvent:
    calendar_id: str
    event_id: str
    etag: str
    draft: CalendarEventDraft
    recurring_event_id: str = ""
    html_link: str = ""
    event_type: str = "default"
    editable: bool = True


class CalendarWriter(CalendarStatusProvider, Protocol):
    def writable_calendars(self) -> tuple[CalendarInfo, ...]: ...

    def get(self, calendar_id: str, event_id: str) -> EditableCalendarEvent: ...

    def create(
        self, calendar_id: str, draft: CalendarEventDraft, request_id: str, *, send_invitations: bool = False,
    ) -> EditableCalendarEvent: ...

    def update(
        self, calendar_id: str, event_id: str, draft: CalendarEventDraft, *,
        etag: str, confirmed: bool = False, send_invitations: bool = False,
    ) -> EditableCalendarEvent: ...

    def delete(
        self, calendar_id: str, event_id: str, *, etag: str, confirmed: bool = False, send_invitations: bool = False,
    ) -> None: ...
