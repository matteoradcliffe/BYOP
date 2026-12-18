from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext, ActorSource, OwnerAuthorizationPolicy
from app.core.modules import MorningSection
from app.core.time import local_day_bounds
from app.integrations.calendar import (
    CalendarAuthenticator,
    CalendarAuthorizationRequiredError,
    CalendarConfigurationError,
    CalendarEvent,
    CalendarInfo,
    CalendarProviderError,
    CalendarProviderStatus,
    CalendarReader,
)
from app.modules.shpe.models import ShpeEvent


LOGGER = logging.getLogger(__name__)
_MAX_QUERY_DAYS = 366
_MAX_RESULT_LIMIT = 100
_MORNING_ACTOR = ActorContext(
    actor_id="calendar-morning",
    display_name="Calendar morning contributor",
    source=ActorSource.SYSTEM,
)


def calendar_event_bounds(
    event: CalendarEvent,
    timezone: ZoneInfo | str,
) -> tuple[datetime, datetime]:
    """Materialize one normalized event as a half-open UTC interval."""

    resolved_timezone = ZoneInfo(timezone) if isinstance(timezone, str) else timezone
    if event.all_day:
        if event.start_date is None or event.end_date_exclusive is None:
            raise ValueError("all-day events require date boundaries")
        start = local_day_bounds(event.start_date, resolved_timezone)[0]
        end = local_day_bounds(event.end_date_exclusive, resolved_timezone)[0]
    else:
        if event.starts_at is None or event.ends_at is None:
            raise ValueError("timed events require datetime boundaries")
        start = _aware_utc(event.starts_at, "event.starts_at")
        end = _aware_utc(event.ends_at, "event.ends_at")
    if end <= start:
        raise ValueError("calendar event end must be after its start")
    return start, end


def intervals_overlap(
    left_start: datetime,
    left_end: datetime,
    right_start: datetime,
    right_end: datetime,
) -> bool:
    """Return whether two valid half-open aware intervals overlap."""

    left_start = _aware_utc(left_start, "left_start")
    left_end = _aware_utc(left_end, "left_end")
    right_start = _aware_utc(right_start, "right_start")
    right_end = _aware_utc(right_end, "right_end")
    if left_end <= left_start:
        raise ValueError("left interval end must be after its start")
    if right_end <= right_start:
        raise ValueError("right interval end must be after its start")
    return left_start < right_end and right_start < left_end


@dataclass(frozen=True, slots=True)
class SHPECalendarConflict:
    shpe_event: ShpeEvent
    calendar_events: tuple[CalendarEvent, ...]

    def __post_init__(self) -> None:
        if not self.calendar_events:
            raise ValueError("a SHPE calendar conflict requires at least one event")


@dataclass(frozen=True, slots=True)
class CalendarEventWindow:
    events: tuple[CalendarEvent, ...]
    limited: bool


class CalendarApplicationService:
    """Authorized, provider-neutral, bounded read workflows for Calendar."""

    def __init__(
        self,
        reader: CalendarReader,
        authenticator: CalendarAuthenticator,
        authorization: OwnerAuthorizationPolicy,
        timezone_name: str,
        *,
        selected_calendar_ids: Sequence[str] = (),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.reader = reader
        self.authenticator = authenticator
        self.authorization = authorization
        self.timezone_name = timezone_name
        self.timezone = ZoneInfo(timezone_name)
        self.selected_calendar_ids = _calendar_ids(selected_calendar_ids)
        self.clock = clock or (lambda: datetime.now(UTC))

    @property
    def selected_calendar_count(self) -> int:
        return len(self.selected_calendar_ids) or 1

    def current_time(self) -> datetime:
        return self._now().astimezone(self.timezone)

    def authorize(self, actor: ActorContext) -> CalendarProviderStatus:
        self.authorization.require_mutation(actor)
        result = self.authenticator.authorize()
        return result if result is not None else self.authenticator.status()

    def provider_status(self, actor: ActorContext) -> CalendarProviderStatus:
        self.authorization.require_read(actor)
        return self.authenticator.status()

    def list_calendars(self, actor: ActorContext) -> tuple[CalendarInfo, ...]:
        self.authorization.require_read(actor)
        configured = set(self.selected_calendar_ids)
        use_primary = not configured or "primary" in configured
        calendars = tuple(
            replace(
                calendar,
                selected=(
                    calendar.id in configured
                    or (calendar.primary and use_primary)
                ),
            )
            for calendar in self.reader.list_calendars()
        )
        return tuple(
            sorted(
                calendars,
                key=lambda item: (
                    0 if item.primary else 1,
                    item.name.casefold(),
                    item.id.casefold(),
                ),
            )
        )

    def selected_calendars(self, actor: ActorContext) -> tuple[CalendarInfo, ...]:
        return tuple(
            calendar for calendar in self.list_calendars(actor) if calendar.selected
        )

    def events_between(
        self,
        actor: ActorContext,
        start: datetime,
        end: datetime,
        calendar_ids: Sequence[str] | None = None,
    ) -> tuple[CalendarEvent, ...]:
        return self.event_window(actor, start, end, calendar_ids).events

    def event_window(
        self,
        actor: ActorContext,
        start: datetime,
        end: datetime,
        calendar_ids: Sequence[str] | None = None,
    ) -> CalendarEventWindow:
        self.authorization.require_read(actor)
        start = _aware_utc(start, "start")
        end = _aware_utc(end, "end")
        if end <= start:
            raise ValueError("end must be after start")
        if end - start > timedelta(days=_MAX_QUERY_DAYS):
            raise ValueError(
                f"calendar ranges cannot exceed {_MAX_QUERY_DAYS} days"
            )
        selected = (
            _calendar_ids(calendar_ids)
            if calendar_ids is not None
            else self.selected_calendar_ids or ("primary",)
        )
        events = self.reader.get_events(
            start,
            end,
            calendar_ids=list(selected),
        )
        result_limit = getattr(self.reader, "max_events", None)
        limited = isinstance(result_limit, int) and len(events) >= result_limit
        normalized: list[CalendarEvent] = []
        for event in events:
            try:
                if (
                    _status(event) == "cancelled"
                    or _invitation_response(event) == "declined"
                ):
                    continue
                event_start, event_end = calendar_event_bounds(event, self.timezone)
                if intervals_overlap(start, end, event_start, event_end):
                    normalized.append(event)
            except (AttributeError, TypeError, ValueError):
                LOGGER.warning("Skipping one malformed normalized calendar event")
        return CalendarEventWindow(tuple(sorted(normalized, key=self._event_key)), limited)

    def events_for_date(
        self,
        actor: ActorContext,
        local_date: date,
    ) -> tuple[CalendarEvent, ...]:
        local_date = _date(local_date, "local_date")
        start, end = local_day_bounds(local_date, self.timezone)
        return self.events_between(actor, start, end)

    def today(self, actor: ActorContext) -> tuple[CalendarEvent, ...]:
        return self.events_for_date(actor, self._today())

    def tomorrow(self, actor: ActorContext) -> tuple[CalendarEvent, ...]:
        return self.events_for_date(actor, self._today() + timedelta(days=1))

    def week(
        self,
        actor: ActorContext,
        *,
        days: int = 7,
    ) -> tuple[CalendarEvent, ...]:
        days = _bounded_positive_int(days, "days", maximum=31)
        first_day = self._today()
        start = local_day_bounds(first_day, self.timezone)[0]
        end = local_day_bounds(first_day + timedelta(days=days), self.timezone)[0]
        return self.events_between(actor, start, end)

    def upcoming(
        self,
        actor: ActorContext,
        *,
        days: int = 30,
        limit: int = 20,
    ) -> tuple[CalendarEvent, ...]:
        days = _bounded_positive_int(days, "days", maximum=_MAX_QUERY_DAYS)
        limit = _bounded_positive_int(limit, "limit", maximum=_MAX_RESULT_LIMIT)
        start = self._now()
        events = self.events_between(actor, start, start + timedelta(days=days))
        return events[:limit]

    def next_event(
        self,
        actor: ActorContext,
        *,
        days: int = 30,
    ) -> CalendarEvent | None:
        events = self.upcoming(actor, days=days, limit=_MAX_RESULT_LIMIT)
        return events[0] if events else None

    def _now(self) -> datetime:
        return _aware_utc(self.clock(), "calendar clock")

    def _today(self) -> date:
        return self._now().astimezone(self.timezone).date()

    def _event_key(self, event: CalendarEvent) -> tuple[object, ...]:
        start, _ = calendar_event_bounds(event, self.timezone)
        local_start = start.astimezone(self.timezone)
        return (
            local_start.date(),
            0 if event.all_day else 1,
            start,
            event.calendar_id.casefold(),
            event.title.casefold(),
            event.id,
        )


class CalendarMorningContributor:
    """Return a bounded, quiet Calendar section for today's schedule."""

    name = "calendar"
    title = "Calendar"
    priority = 5

    def __init__(
        self,
        service: CalendarApplicationService,
        *,
        max_items: int = 5,
    ) -> None:
        self.service = service
        self.max_items = _bounded_positive_int(
            max_items,
            "max_items",
            maximum=10,
        )

    def build_morning_section(self) -> MorningSection | None:
        try:
            events = self.service.today(_MORNING_ACTOR)
        except (
            CalendarConfigurationError,
            CalendarAuthorizationRequiredError,
        ) as exc:
            LOGGER.debug(
                "Calendar morning contribution not configured: %s",
                type(exc).__name__,
            )
            return None
        except CalendarProviderError as exc:
            LOGGER.warning(
                "Calendar morning provider unavailable: type=%s code=%s",
                type(exc).__name__,
                getattr(exc, "code", "calendar_provider_error"),
            )
            return None
        if not events:
            return None

        from .calendar_presentation import calendar_event_morning_item

        return MorningSection(
            module=self.name,
            title=self.title,
            items=tuple(
                calendar_event_morning_item(event, self.service.timezone_name)
                for event in events[: self.max_items]
            ),
            summary=(
                _more_events_summary(len(events) - self.max_items)
                if len(events) > self.max_items
                else ""
            ),
            priority=self.priority,
        )


class SHPECalendarConflictEnricher:
    """Compare SHPE UTC intervals with one bounded normalized Calendar read."""

    def __init__(self, calendar_service: CalendarApplicationService) -> None:
        self.calendar_service = calendar_service

    def conflicts_for_events(
        self,
        actor: ActorContext,
        events: Sequence[ShpeEvent],
    ) -> tuple[SHPECalendarConflict, ...]:
        shpe_events = tuple(events)
        if not shpe_events:
            return ()
        start = min(event.starts_at for event in shpe_events)
        end = max(event.ends_at for event in shpe_events)
        calendar_events = self.calendar_service.events_between(actor, start, end)
        if not calendar_events:
            return ()

        calendar_windows = tuple(
            (
                event,
                *calendar_event_bounds(event, self.calendar_service.timezone),
            )
            for event in calendar_events
            if _invitation_response(event) != "declined"
        )
        conflicts: list[SHPECalendarConflict] = []
        for shpe_event in shpe_events:
            matches = tuple(
                calendar_event
                for calendar_event, calendar_start, calendar_end in calendar_windows
                if intervals_overlap(
                    shpe_event.starts_at,
                    shpe_event.ends_at,
                    calendar_start,
                    calendar_end,
                )
            )
            if matches:
                conflicts.append(SHPECalendarConflict(shpe_event, matches))
        return tuple(conflicts)


def _aware_utc(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _date(value: date, field_name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{field_name} must be a date")
    return value


def _bounded_positive_int(value: int, field_name: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{field_name} must be an integer from 1 to {maximum}")
    return value


def _calendar_ids(values: Sequence[str]) -> tuple[str, ...]:
    if isinstance(values, str):
        raise CalendarConfigurationError(
            "selected calendar IDs must be a sequence of IDs"
        )
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        candidate = str(value).strip()
        if not candidate:
            raise CalendarConfigurationError("selected calendar IDs cannot be empty")
        if candidate not in seen:
            seen.add(candidate)
            normalized.append(candidate)
    return tuple(normalized)


def _status(event: CalendarEvent) -> str:
    value = getattr(event.status, "value", event.status)
    return str(value).strip().casefold()


def _invitation_response(event: CalendarEvent) -> str:
    response = getattr(event, "invitation_response", None)
    value = getattr(response, "value", response)
    return str(value).strip().casefold() if value is not None else ""


def _more_events_summary(count: int) -> str:
    return f"{count} more event{'s' if count != 1 else ''} today."


__all__ = [
    "CalendarApplicationService",
    "CalendarMorningContributor",
    "SHPECalendarConflict",
    "SHPECalendarConflictEnricher",
    "calendar_event_bounds",
    "intervals_overlap",
]
