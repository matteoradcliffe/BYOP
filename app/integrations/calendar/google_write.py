"""Explicit owner-authorized Google Calendar writes using a separate grant."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .google import (
    GoogleCalendarAuthenticator,
    GoogleCalendarReader,
    _AuthRuntime,
    _Credentials,
    _DefaultAuthRuntime,
    _Response,
    _google_authorized_session,
    _parse_date,
    _parse_datetime,
)
from .models import (
    CalendarAuthorizationRequiredError,
    CalendarConfigurationError,
    CalendarInfo,
    CalendarProviderError,
    CalendarProviderStatus,
    CalendarRateLimitError,
)
from .writer import CalendarEventDraft, EditableCalendarEvent


GOOGLE_CALENDAR_WRITE_SCOPES = ("https://www.googleapis.com/auth/calendar.events",)
GOOGLE_CALENDAR_WRITE_TOKEN_NAME = "google_calendar_dashboard_write_token.json"

_API_ROOT = "https://www.googleapis.com/calendar/v3/calendars"
_CREATE_MARKER = "personalOpsCreate"
_ETAG = re.compile(r'"[\x21\x23-\x7e]{1,510}"')
_ATTENDEE_FIELDS = {"email", "displayName", "optional", "resource", "responseStatus", "comment", "additionalGuests"}


class _WriteAuthRuntime(_DefaultAuthRuntime):
    def load_credentials(self, token_path: Path, scopes: Sequence[str]) -> _Credentials:
        # google-auth's explicit scopes argument does not establish what was granted.
        with token_path.open(encoding="utf-8") as handle:
            stored = json.load(handle)
        stored_scopes = stored.get("scopes") if isinstance(stored, dict) else None
        if not isinstance(stored_scopes, list) or not all(scope in stored_scopes for scope in scopes):
            raise ValueError("The saved Calendar editing grant lacks the required scope.")
        return super().load_credentials(token_path, scopes)


class _WriteAuthenticator(GoogleCalendarAuthenticator):
    required_scopes = GOOGLE_CALENDAR_WRITE_SCOPES
    scope_label = "Calendar editing"
    authorization_options = {"prompt": "consent"}

    @classmethod
    def _has_required_scopes(cls, credentials: _Credentials) -> bool:
        granted = getattr(credentials, "granted_scopes", None)
        if granted is not None and not all(scope in granted for scope in cls.required_scopes):
            return False
        return super()._has_required_scopes(credentials)


class _WriteSession(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str],
        headers: Mapping[str, str],
        json: Mapping[str, object] | None,
        timeout: float,
        allow_redirects: bool,
    ) -> _Response: ...

    def close(self) -> None: ...


class GoogleCalendarWriter:
    """Perform user-submitted event changes. The caller restricts calendar selection."""

    def __init__(
        self,
        credentials_path: Path,
        read_token_path: Path,
        timezone_name: str = "UTC",
        *,
        auth_runtime: _AuthRuntime | None = None,
        session_factory: Callable[[_Credentials], _WriteSession] | None = None,
    ) -> None:
        read_token_path = Path(read_token_path)
        write_token_path = read_token_path.with_name(GOOGLE_CALENDAR_WRITE_TOKEN_NAME)
        if write_token_path.resolve() == read_token_path.resolve():
            raise CalendarConfigurationError("The Calendar reading and editing grants need separate files.")
        self._authenticator = _WriteAuthenticator(
            credentials_path, write_token_path, runtime=auth_runtime or _WriteAuthRuntime(),
        )
        read_authenticator = GoogleCalendarAuthenticator(credentials_path, read_token_path, runtime=auth_runtime)
        self._reader = GoogleCalendarReader(read_authenticator, timezone_name=timezone_name)
        self._timezone = ZoneInfo(timezone_name)
        self._session_factory = session_factory or self._google_session

    def status(self) -> CalendarProviderStatus:
        return self._authenticator.status()

    def authorize(self) -> CalendarProviderStatus:
        return self._authenticator.authorize()

    def writable_calendars(self) -> tuple[CalendarInfo, ...]:
        return self._reader.list_calendars(writers_only=True)

    def probe_access(self) -> None:
        """Check the editing grant with a read request and request no event details."""
        self._request("GET", _events_url("primary"), query={"maxResults": "1", "fields": "kind"})

    def get(self, calendar_id: str, event_id: str) -> EditableCalendarEvent:
        raw = self._request("GET", _events_url(calendar_id, event_id))
        return _event_view(calendar_id, raw)

    def create(
        self, calendar_id: str, draft: CalendarEventDraft, request_id: str, *, send_invitations: bool = False,
    ) -> EditableCalendarEvent:
        if draft.attendees and not send_invitations:
            raise ValueError("Choose to send invitations when adding guests to an event.")
        try:
            event_id = "pos" + UUID(request_id).hex
        except (AttributeError, TypeError, ValueError):
            raise ValueError("Open the new event form again before trying to save.") from None
        url = _events_url(calendar_id)
        payload = self._event_payload(draft)
        canonical = json.dumps([payload, bool(send_invitations)], ensure_ascii=False, sort_keys=True)
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
        payload.update(id=event_id, extendedProperties={"private": {_CREATE_MARKER: fingerprint}})
        try:
            raw = self._request("POST", url, payload=payload, send_invitations=send_invitations)
        except CalendarProviderError as error:
            if error.code != "event_exists":
                raise
            # Google supports a client-provided event ID and rejects duplicate inserts.
            raw = self._request("GET", _events_url(calendar_id, event_id))
            properties = _dict(_dict(raw.get("extendedProperties")).get("private"))
            if (raw.get("id") != event_id or properties.get(_CREATE_MARKER) != fingerprint
                    or raw.get("status") == "cancelled"):
                raise CalendarProviderError(
                    "An event already used this form. Open a new form to save a different event.",
                    code="request_conflict",
                ) from None
        return _event_view(calendar_id, raw)

    def update(
        self, calendar_id: str, event_id: str, draft: CalendarEventDraft, *,
        etag: str, confirmed: bool = False, send_invitations: bool = False,
    ) -> EditableCalendarEvent:
        url = _events_url(calendar_id, event_id)
        raw = self._request("GET", url)
        current = _event_view(calendar_id, raw)
        _check_change(raw, current, etag, confirmed, has_guests=bool(draft.attendees))
        if current.recurring_event_id and draft.recurrence:
            raise ValueError("Change repetition from the series, or leave this occurrence's repetition as it is.")
        old = current.draft
        guests_changed = {email.casefold() for email in draft.attendees} != {email.casefold() for email in old.attendees}
        if guests_changed and not send_invitations:
            raise ValueError("Choose to notify guests before adding or removing them.")
        zone = _dict(raw.get("start")).get("timeZone")
        payload = self._event_payload(draft, existing_timezone=zone)
        changes = {
            google_key: payload[google_key]
            for field, google_key in (
                ("title", "summary"), ("description", "description"), ("location", "location"),
                ("recurrence", "recurrence"), ("reminder_minutes", "reminders"),
            )
            if getattr(draft, field) != getattr(old, field)
        }
        if not _same_time(draft.start, old.start) or not _same_time(draft.end, old.end):
            changes.update(start=payload["start"], end=payload["end"])
        if guests_changed:
            previous_guests = {_attendee_email(attendee).casefold(): attendee for attendee in _attendees(raw)}
            changes["attendees"] = [
                {**{key: value for key, value in previous_guests.get(email.casefold(), {}).items() if key in _ATTENDEE_FIELDS}, "email": email}
                for email in draft.attendees
            ]
        if not changes:
            return current
        updated = self._request("PATCH", url, payload=changes, etag=etag, send_invitations=send_invitations)
        return _event_view(calendar_id, updated)

    def delete(
        self, calendar_id: str, event_id: str, *, etag: str, confirmed: bool = False, send_invitations: bool = False,
    ) -> None:
        url = _events_url(calendar_id, event_id)
        raw = self._request("GET", url)
        _check_change(raw, _event_view(calendar_id, raw), etag, confirmed)
        self._request("DELETE", url, etag=etag, send_invitations=send_invitations)

    def _event_payload(self, draft: CalendarEventDraft, *, existing_timezone: object = None) -> dict[str, object]:
        zone = _timezone(existing_timezone) or self._timezone
        reminder = draft.reminder_minutes
        reminders = {"useDefault": True} if reminder is None else {
            "useDefault": False, "overrides": [] if reminder == -1 else [{"method": "popup", "minutes": reminder}],
        }
        return {
            "summary": draft.title, "description": draft.description, "location": draft.location,
            "start": _timing(draft.start, zone), "end": _timing(draft.end, zone),
            "attendees": [{"email": email} for email in draft.attendees],
            "recurrence": list(draft.recurrence), "reminders": reminders,
        }

    def _request(
        self, method: str, url: str, *, payload: Mapping[str, object] | None = None,
        etag: str | None = None, send_invitations: bool = False, query: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        credentials = self._authenticator.credentials()
        params = (query or {}) if method == "GET" else {"sendUpdates": "all" if send_invitations else "none"}
        try:
            with closing(self._session_factory(credentials)) as session:
                response = session.request(
                    method, url, params=params, json=payload, headers={"If-Match": etag} if etag is not None else {},
                    timeout=12, allow_redirects=False,
                )
                status = response.status_code
                if status == 204 and method == "DELETE":
                    return {}
                if 200 <= status < 300:
                    result = response.json()
                    if isinstance(result, dict):
                        return result
                    raise CalendarProviderError("Google Calendar returned an invalid response.", code="invalid_response")
                _raise_request_error(status)
        except (CalendarConfigurationError, CalendarAuthorizationRequiredError, CalendarProviderError):
            raise
        except Exception:
            detail = "Google Calendar could not be reached." if method == "GET" else (
                "Google Calendar did not confirm the change. Check the event before trying again."
            )
            raise CalendarProviderError(detail, code="transport_error") from None

    @staticmethod
    def _google_session(credentials: _Credentials) -> _WriteSession:
        # Never retry a write behind the owner's back. The create ID is stable on resubmission.
        return _google_authorized_session(credentials, max_refresh_attempts=0)


def _events_url(calendar_id: str, event_id: str | None = None) -> str:
    parts = (calendar_id,) if event_id is None else (calendar_id, event_id)
    if any(not isinstance(part, str) or part.strip() in ("", ".", "..") or len(part) > 1024 for part in parts):
        raise ValueError("Choose an available calendar and event.")
    base = f"{_API_ROOT}/{quote(calendar_id, safe='')}/events"
    return base if event_id is None else f"{base}/{quote(event_id, safe='')}"


def _raise_request_error(status: int) -> None:
    if status == 401:
        raise CalendarAuthorizationRequiredError("Reconnect Calendar editing and try again.", code="write_authorization_rejected")
    if status == 429:
        raise CalendarRateLimitError(code="rate_limited")
    descriptions = {
        400: ("invalid_request", "Google Calendar did not accept those event details."),
        403: ("write_denied", "Google Calendar denied access to change this event."),
        404: ("event_not_found", "That calendar or event is no longer available."),
        409: ("event_exists", "Google Calendar reported a conflict with another event."),
        410: ("event_not_found", "That calendar or event is no longer available."),
        412: ("event_changed", "This event changed. Reopen it before saving your edits."),
    }
    code, detail = descriptions.get(status, ("provider_error", "Google Calendar could not confirm the requested change."))
    raise CalendarProviderError(detail, code=code)


def _timing(value: date | datetime, zone: ZoneInfo) -> dict[str, str]:
    if not isinstance(value, datetime):
        return {"date": value.isoformat()}
    return {"dateTime": value.astimezone(zone).isoformat(timespec="seconds"), "timeZone": zone.key}


def _parse_timing(value: object) -> date | datetime:
    raw = _dict(value)
    if "dateTime" in raw:
        timestamp = _parse_datetime(raw["dateTime"], "event time", raw.get("timeZone"))
        zone = _timezone(raw.get("timeZone"))
        return timestamp.astimezone(zone) if zone else timestamp
    return _parse_date(raw.get("date"), "event date")


def _timezone(value: object) -> ZoneInfo | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        return None


def _same_time(first: date | datetime, second: date | datetime) -> bool:
    if isinstance(first, datetime) and isinstance(second, datetime):
        return first.astimezone(UTC) == second.astimezone(UTC)
    return first == second


def _dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _attendees(raw: Mapping[str, object]) -> tuple[dict[str, object], ...]:
    attendees = raw.get("attendees")
    return tuple(item for item in attendees if isinstance(item, dict)) if isinstance(attendees, list) else ()


def _attendee_email(attendee: Mapping[str, object]) -> str:
    return _text(attendee.get("email"))


def _reminder(raw: object) -> int | None:
    reminders = _dict(raw)
    if reminders.get("useDefault", True):
        return None
    overrides = reminders.get("overrides")
    if isinstance(overrides, list):
        for override in overrides:
            if isinstance(override, dict):
                minutes = override.get("minutes")
                if type(minutes) is int and 0 <= minutes <= 40320:
                    return minutes
    return -1


def _event_view(calendar_id: str, raw: Mapping[str, object]) -> EditableCalendarEvent:
    if raw.get("status") == "cancelled":
        raise CalendarProviderError("This event has been cancelled.", code="event_not_found")
    try:
        event_id, etag = _text(raw.get("id")), _text(raw.get("etag"))
        if not event_id or not _ETAG.fullmatch(etag):
            raise ValueError("Invalid event identity or version.")
        recurrence = raw.get("recurrence")
        if recurrence is not None and not isinstance(recurrence, list):
            raise ValueError("Invalid repeat rules.")
        draft = CalendarEventDraft(
            title=_text(raw.get("summary")) or "Untitled event",
            start=_parse_timing(raw.get("start")), end=_parse_timing(raw.get("end")),
            description=_text(raw.get("description")), location=_text(raw.get("location")),
            attendees=tuple(email for item in _attendees(raw) if (email := _attendee_email(item))),
            reminder_minutes=_reminder(raw.get("reminders")), recurrence=tuple(recurrence or ()),
        )
        link = _text(raw.get("htmlLink"))
        parsed = urlsplit(link)
        if parsed.scheme != "https" or parsed.netloc not in {"www.google.com", "calendar.google.com"}:
            link = ""
        event_type = _text(raw.get("eventType")) or "default"
        organizer = _dict(raw.get("organizer"))
        editable = event_type == "default" and not raw.get("locked") and not raw.get("attendeesOmitted") and (
            not organizer or organizer.get("self") is True
        )
        return EditableCalendarEvent(
            calendar_id, event_id, etag, draft, _text(raw.get("recurringEventId")), link, event_type, editable,
        )
    except (TypeError, ValueError, OverflowError):
        raise CalendarProviderError("Google Calendar returned an event that could not be opened for editing.", code="invalid_response") from None


def _check_change(
    raw: Mapping[str, object], event: EditableCalendarEvent, etag: str, confirmed: bool, *, has_guests: bool = False,
) -> None:
    if event.etag != etag:
        _raise_request_error(412)
    if not event.editable:
        raise ValueError("Open this event in Google Calendar to make changes.")
    if not confirmed and (has_guests or _attendees(raw) or event.recurring_event_id or event.draft.recurrence):
        raise ValueError("Confirm the change to this recurring event or event with guests.")
