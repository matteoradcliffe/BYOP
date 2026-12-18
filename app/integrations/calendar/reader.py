from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from .models import CalendarEvent, CalendarInfo, CalendarProviderStatus


class CalendarStatusProvider(Protocol):
    def status(self) -> CalendarProviderStatus: ...


class CalendarAuthenticator(CalendarStatusProvider, Protocol):
    def authorize(self) -> CalendarProviderStatus: ...


class CalendarReader(Protocol):
    def list_calendars(self) -> tuple[CalendarInfo, ...]: ...

    def get_events(
        self,
        start: datetime,
        end: datetime,
        calendar_ids: Sequence[str] | None = None,
    ) -> tuple[CalendarEvent, ...]: ...


__all__ = [
    "CalendarAuthenticator",
    "CalendarReader",
    "CalendarStatusProvider",
]
