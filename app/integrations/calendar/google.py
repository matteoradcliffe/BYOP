from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from datetime import UTC, date, datetime, time as datetime_time
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import (
    CalendarAuthorizationRequiredError,
    CalendarConfigurationError,
    CalendarEvent,
    CalendarInfo,
    CalendarProviderError,
    CalendarProviderStatus,
    CalendarRateLimitError,
)

if TYPE_CHECKING:
    from google.auth.transport.requests import AuthorizedSession


GOOGLE_CALENDAR_READONLY_SCOPES = (
    "https://www.googleapis.com/auth/calendar.events.readonly",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
)

_CALENDAR_LIST_URL = "https://www.googleapis.com/calendar/v3/users/me/calendarList"
_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events"
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_RATE_LIMIT_REASONS = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}
)


class _Credentials(Protocol):
    valid: bool
    expired: bool
    refresh_token: str | None
    scopes: Sequence[str] | None
    expiry: datetime | None

    def has_scopes(self, scopes: Sequence[str]) -> bool: ...

    def to_json(self) -> str: ...


class _InstalledFlow(Protocol):
    def run_local_server(self, **kwargs: object) -> _Credentials: ...


class _AuthRuntime(Protocol):
    def load_credentials(
        self, token_path: Path, scopes: Sequence[str]
    ) -> _Credentials: ...

    def create_installed_flow(
        self, credentials_path: Path, scopes: Sequence[str]
    ) -> _InstalledFlow: ...

    def refresh(self, credentials: _Credentials) -> None: ...


class _Response(Protocol):
    status_code: int
    headers: Mapping[str, str]

    def json(self) -> object: ...


class _Session(Protocol):
    def get(
        self,
        url: str,
        *,
        params: Mapping[str, object],
        timeout: float,
    ) -> _Response: ...

    def close(self) -> None: ...


def _google_authorized_session(
    credentials: _Credentials, *, max_refresh_attempts: int | None = None,
) -> AuthorizedSession:
    try:
        from google.auth.transport.requests import AuthorizedSession
    except ImportError:
        raise CalendarConfigurationError(
            "Google Calendar dependencies are not installed.",
            code="dependencies_missing",
        ) from None
    if max_refresh_attempts is None:
        return AuthorizedSession(credentials)
    return AuthorizedSession(credentials, max_refresh_attempts=max_refresh_attempts)


class _GoogleDependencyUnavailable(RuntimeError):
    pass


class _RefreshRejected(RuntimeError):
    pass


class _DefaultAuthRuntime:
    """Lazy bridge so importing the application never requires Google packages."""

    def load_credentials(
        self, token_path: Path, scopes: Sequence[str]
    ) -> _Credentials:
        try:
            from google.oauth2.credentials import Credentials
        except ImportError as exc:
            raise _GoogleDependencyUnavailable from exc
        return Credentials.from_authorized_user_file(str(token_path), scopes)

    def create_installed_flow(
        self, credentials_path: Path, scopes: Sequence[str]
    ) -> _InstalledFlow:
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError as exc:
            raise _GoogleDependencyUnavailable from exc
        return InstalledAppFlow.from_client_secrets_file(
            str(credentials_path),
            tuple(scopes),
            autogenerate_code_verifier=True,
        )

    def refresh(self, credentials: _Credentials) -> None:
        try:
            from google.auth.exceptions import RefreshError
            from google.auth.transport.requests import Request
        except ImportError as exc:
            raise _GoogleDependencyUnavailable from exc
        try:
            credentials.refresh(Request())  # type: ignore[attr-defined]
        except RefreshError as exc:
            details = exc.args[1] if len(exc.args) > 1 else None
            if not exc.retryable and isinstance(details, dict) and details.get("error") == "invalid_grant":
                raise _RefreshRejected from exc
            raise


class GoogleCalendarAuthenticator:
    """Installed-desktop OAuth owner for one local Google Calendar account."""

    provider = "google"
    required_scopes = GOOGLE_CALENDAR_READONLY_SCOPES
    scope_label = "read-only Calendar"
    authorization_options: Mapping[str, object] = {}

    def __init__(
        self,
        credentials_path: Path,
        token_path: Path,
        *,
        runtime: _AuthRuntime | None = None,
        authorization_timeout_seconds: int = 180,
    ) -> None:
        if authorization_timeout_seconds < 1:
            raise ValueError("authorization_timeout_seconds must be positive")
        self.credentials_path = Path(credentials_path)
        self.token_path = Path(token_path)
        self.runtime = runtime or _DefaultAuthRuntime()
        self.authorization_timeout_seconds = authorization_timeout_seconds

    def status(self) -> CalendarProviderStatus:
        configured = self._installed_credentials_configured()
        if not configured:
            return self._status(False, False, "Desktop OAuth credentials are not configured.")
        if not self.token_path.is_file():
            return self._status(True, False, "Google Calendar authorization is required.")
        try:
            credentials = self.runtime.load_credentials(
                self.token_path, self.required_scopes
            )
        except _GoogleDependencyUnavailable:
            return self._status(
                True, False, "Google Calendar dependencies are not installed."
            )
        except Exception:
            return self._status(True, False, "Stored Google authorization is invalid.")
        if not self._has_required_scopes(credentials):
            return self._status(
                True, False, "Stored Google authorization has insufficient scopes."
            )
        if bool(getattr(credentials, "valid", False)):
            return self._status(True, True, "Google Calendar is authorized.")
        if bool(getattr(credentials, "expired", False)) and bool(
            getattr(credentials, "refresh_token", None)
        ):
            return self._status(
                True, True, "Google Calendar authorization will refresh when needed."
            )
        return self._status(True, False, "Google Calendar authorization is required.")

    def authorize(self) -> CalendarProviderStatus:
        self._require_installed_credentials()
        try:
            flow = self.runtime.create_installed_flow(
                self.credentials_path, self.required_scopes
            )
            credentials = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                open_browser=True,
                timeout_seconds=self.authorization_timeout_seconds,
                **self.authorization_options,
            )
        except _GoogleDependencyUnavailable:
            raise CalendarConfigurationError(
                "Google Calendar dependencies are not installed.",
                code="dependencies_missing",
            ) from None
        except CalendarProviderError:
            raise
        except Exception:
            raise CalendarProviderError(
                "Google Calendar authorization did not complete.",
                code="authorization_failed",
            ) from None
        if not self._has_required_scopes(credentials):
            raise CalendarAuthorizationRequiredError(
                f"The required {self.scope_label} permissions were not granted.",
                code="insufficient_scopes",
            )
        self._persist_credentials(credentials)
        return self._status(True, True, "Google Calendar is authorized.")

    def credentials(self) -> _Credentials:
        self._require_installed_credentials()
        if not self.token_path.is_file():
            raise CalendarAuthorizationRequiredError(code="authorization_required")
        try:
            credentials = self.runtime.load_credentials(
                self.token_path, self.required_scopes
            )
        except _GoogleDependencyUnavailable:
            raise CalendarConfigurationError(
                "Google Calendar dependencies are not installed.",
                code="dependencies_missing",
            ) from None
        except Exception:
            raise CalendarAuthorizationRequiredError(
                "Stored Google Calendar authorization is invalid; reconnect it.",
                code="invalid_token",
            ) from None
        if not self._has_required_scopes(credentials):
            raise CalendarAuthorizationRequiredError(
                "Stored Google Calendar authorization lacks the required permissions.",
                code="insufficient_scopes",
            )
        if bool(getattr(credentials, "valid", False)):
            return credentials
        if bool(getattr(credentials, "expired", False)) and bool(
            getattr(credentials, "refresh_token", None)
        ):
            try:
                self.runtime.refresh(credentials)
            except _RefreshRejected:
                self.invalidate()
                raise CalendarAuthorizationRequiredError(
                    "Google Calendar authorization expired or was revoked; reconnect it.",
                    code="refresh_rejected",
                ) from None
            except _GoogleDependencyUnavailable:
                raise CalendarConfigurationError(
                    "Google Calendar dependencies are not installed.",
                    code="dependencies_missing",
                ) from None
            except Exception:
                raise CalendarProviderError(
                    "Google Calendar authorization could not be refreshed.",
                    code="refresh_failed",
                ) from None
            if not bool(getattr(credentials, "valid", False)):
                raise CalendarAuthorizationRequiredError(
                    "Google Calendar authorization is no longer valid; reconnect it.",
                    code="refresh_invalid",
                )
            self._persist_credentials(credentials)
            return credentials
        raise CalendarAuthorizationRequiredError(code="authorization_required")

    def invalidate(self) -> None:
        """Remove an unusable local token without making a remote write request."""

        try:
            self.token_path.unlink(missing_ok=True)
        except OSError:
            # The user still receives an authorization error; a locked token file must
            # never turn into a raw filesystem exception or secret-bearing message.
            pass

    def _installed_credentials_configured(self) -> bool:
        try:
            self._read_installed_client_config()
        except CalendarConfigurationError:
            return False
        return True

    def _require_installed_credentials(self) -> None:
        self._read_installed_client_config()

    def _read_installed_client_config(self) -> dict[str, object]:
        try:
            with self.credentials_path.open("r", encoding="utf-8") as handle:
                value = json.load(handle)
        except (OSError, json.JSONDecodeError):
            raise CalendarConfigurationError(
                "Desktop OAuth credentials are not configured.",
                code="credentials_missing",
            ) from None
        installed = value.get("installed") if isinstance(value, dict) else None
        if not isinstance(installed, dict) or not all(
            isinstance(installed.get(key), str) and installed[key].strip()
            for key in ("client_id", "auth_uri", "token_uri")
        ):
            raise CalendarConfigurationError(
                "The Google OAuth client must be configured as a Desktop app.",
                code="invalid_desktop_credentials",
            )
        return installed

    def _persist_credentials(self, credentials: _Credentials) -> None:
        try:
            serialized = credentials.to_json()
            json.loads(serialized)
        except Exception:
            raise CalendarProviderError(
                "Google Calendar authorization could not be stored.",
                code="token_serialize_failed",
            ) from None
        parent = self.token_path.parent
        temporary_path: Path | None = None
        try:
            parent.mkdir(parents=True, exist_ok=True)
            descriptor, raw_path = tempfile.mkstemp(
                prefix=f".{self.token_path.name}.", suffix=".tmp", dir=parent
            )
            temporary_path = Path(raw_path)
            try:
                os.chmod(temporary_path, 0o600)
            except OSError:
                pass
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, self.token_path)
            temporary_path = None
        except OSError:
            raise CalendarProviderError(
                "Google Calendar authorization could not be stored securely.",
                code="token_store_failed",
            ) from None
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass

    @classmethod
    def _has_required_scopes(cls, credentials: _Credentials) -> bool:
        has_scopes = getattr(credentials, "has_scopes", None)
        if callable(has_scopes):
            try:
                return bool(has_scopes(cls.required_scopes))
            except Exception:
                return False
        scopes = set(getattr(credentials, "scopes", ()) or ())
        return set(cls.required_scopes).issubset(scopes)

    @classmethod
    def _status(
        cls, configured: bool, authorized: bool, detail: str
    ) -> CalendarProviderStatus:
        return CalendarProviderStatus(cls.provider, configured, authorized, detail)


class GoogleCalendarReader:
    """Bounded, read-only Google Calendar REST adapter."""

    def __init__(
        self,
        authenticator: GoogleCalendarAuthenticator,
        timezone_name: str,
        *,
        session_factory: Callable[[_Credentials], _Session] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        page_size: int = 250,
        max_events: int = 500,
        max_calendars: int = 50,
        max_pages: int = 20,
        max_retries: int = 3,
        request_timeout_seconds: float = 20.0,
    ) -> None:
        if not 1 <= page_size <= 250:
            raise ValueError("page_size must be between 1 and 250")
        for value, name in (
            (max_events, "max_events"),
            (max_calendars, "max_calendars"),
            (max_pages, "max_pages"),
        ):
            if value < 1:
                raise ValueError(f"{name} must be positive")
        if not 0 <= max_retries <= 5:
            raise ValueError("max_retries must be between 0 and 5")
        if request_timeout_seconds <= 0:
            raise ValueError("request_timeout_seconds must be positive")
        self.authenticator = authenticator
        self.timezone_name = timezone_name
        self.timezone = ZoneInfo(timezone_name)
        self.session_factory = session_factory or _google_authorized_session
        self.sleep = sleep
        self.page_size = page_size
        self.max_events = max_events
        self.max_calendars = max_calendars
        self.max_pages = max_pages
        self.max_retries = max_retries
        self.request_timeout_seconds = request_timeout_seconds
        self._calendar_names: dict[str, str] = {}
        self._calendar_metadata_loaded = False

    def probe_access(self) -> None:
        """Confirm read authorization without requesting calendar or event details."""
        with closing(self._session()) as session:
            self._get_json(session, _CALENDAR_LIST_URL, {"maxResults": 1, "fields": "kind"})

    def list_calendars(self, *, writers_only: bool = False) -> tuple[CalendarInfo, ...]:
        session = self._session()
        return self._list_calendars(session, writers_only=writers_only)

    def _list_calendars(
        self, session: _Session, *, writers_only: bool = False,
    ) -> tuple[CalendarInfo, ...]:
        calendars: list[CalendarInfo] = []
        page_token: str | None = None
        seen_tokens: set[str] = set()
        for _ in range(self.max_pages):
            remaining = self.max_calendars - len(calendars)
            if remaining <= 0:
                break
            params: dict[str, object] = {
                "maxResults": min(self.page_size, remaining),
                "showHidden": False,
            }
            if writers_only:
                params["minAccessRole"] = "writer"
            if page_token is not None:
                params["pageToken"] = page_token
            payload = self._get_json(session, _CALENDAR_LIST_URL, params)
            for raw in self._items(payload):
                if writers_only and raw.get("accessRole") not in ("writer", "owner"):
                    continue
                try:
                    calendars.append(self._calendar_from_google(raw))
                except (TypeError, ValueError):
                    continue
                if len(calendars) >= self.max_calendars:
                    break
            next_token = self._next_page_token(payload)
            if next_token is None or len(calendars) >= self.max_calendars:
                break
            if next_token in seen_tokens:
                raise CalendarProviderError(
                    "Google Calendar returned an invalid pagination sequence.",
                    code="repeated_page_token",
                )
            seen_tokens.add(next_token)
            page_token = next_token
        else:
            raise CalendarProviderError(
                "Google Calendar exceeded the safe pagination limit.",
                code="pagination_limit",
            )
        result = tuple(
            sorted(calendars, key=lambda item: (not item.primary, item.name.casefold()))
        )
        self._calendar_names.update((item.id, item.name) for item in result)
        primary = next((item for item in result if item.primary), None)
        if primary is not None:
            self._calendar_names["primary"] = primary.name
        self._calendar_metadata_loaded = True
        return result

    def get_events(
        self,
        start: datetime,
        end: datetime,
        calendar_ids: Sequence[str] | None = None,
    ) -> tuple[CalendarEvent, ...]:
        start = self._aware(start, "start")
        end = self._aware(end, "end")
        if end <= start:
            raise ValueError("end must be after start")
        identifiers = self._calendar_ids(calendar_ids)
        if not identifiers:
            return ()
        session = self._session()
        if not self._calendar_metadata_loaded:
            self._list_calendars(session)
        events: list[CalendarEvent] = []
        successful_calendars = 0
        missing_calendars = 0
        for calendar_id in identifiers:
            try:
                self._append_calendar_events(session, calendar_id, start, end, events)
            except CalendarProviderError as exc:
                if exc.code != "calendar_not_found":
                    raise
                missing_calendars += 1
                continue
            successful_calendars += 1
            if len(events) >= self.max_events:
                break
        if missing_calendars and successful_calendars == 0:
            raise CalendarProviderError(
                "The selected Google calendar no longer exists or is unavailable.",
                code="calendar_not_found",
            )
        return tuple(sorted(events, key=self._event_sort_key))

    def _calendar_ids(self, calendar_ids: Sequence[str] | None) -> tuple[str, ...]:
        if calendar_ids is None:
            calendars = self.list_calendars()
            selected = tuple(item.id for item in calendars if item.selected)
            if selected:
                return selected[: self.max_calendars]
            primary = tuple(item.id for item in calendars if item.primary)
            return primary[:1] if primary else ("primary",)
        normalized: list[str] = []
        seen: set[str] = set()
        for value in calendar_ids:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("calendar_ids must contain non-empty strings")
            identifier = value.strip()
            if identifier in seen:
                continue
            seen.add(identifier)
            normalized.append(identifier)
            if len(normalized) > self.max_calendars:
                raise ValueError(
                    f"calendar_ids cannot contain more than {self.max_calendars} values"
                )
        return tuple(normalized)

    def _append_calendar_events(
        self,
        session: _Session,
        calendar_id: str,
        start: datetime,
        end: datetime,
        events: list[CalendarEvent],
    ) -> None:
        url = _EVENTS_URL.format(calendar_id=quote(calendar_id, safe=""))
        page_token: str | None = None
        seen_tokens: set[str] = set()
        for _ in range(self.max_pages):
            remaining = self.max_events - len(events)
            if remaining <= 0:
                return
            params: dict[str, object] = {
                "singleEvents": True,
                "orderBy": "startTime",
                "showDeleted": False,
                "timeMin": self._rfc3339(start),
                "timeMax": self._rfc3339(end),
                "timeZone": self.timezone_name,
                "maxResults": min(self.page_size, remaining),
            }
            if page_token is not None:
                params["pageToken"] = page_token
            payload = self._get_json(session, url, params)
            for raw in self._items(payload):
                if str(raw.get("status", "confirmed")).casefold() == "cancelled":
                    continue
                try:
                    events.append(
                        self._event_from_google(
                            calendar_id,
                            self._calendar_names.get(calendar_id, ""),
                            raw,
                        )
                    )
                except (TypeError, ValueError):
                    continue
                if len(events) >= self.max_events:
                    return
            next_token = self._next_page_token(payload)
            if next_token is None:
                return
            if next_token in seen_tokens:
                raise CalendarProviderError(
                    "Google Calendar returned an invalid pagination sequence.",
                    code="repeated_page_token",
                )
            seen_tokens.add(next_token)
            page_token = next_token
        raise CalendarProviderError(
            "Google Calendar exceeded the safe pagination limit.",
            code="pagination_limit",
        )

    def _session(self) -> _Session:
        credentials = self.authenticator.credentials()
        try:
            return self.session_factory(credentials)
        except ImportError:
            raise CalendarConfigurationError(
                "Google Calendar dependencies are not installed.",
                code="dependencies_missing",
            ) from None
        except CalendarProviderError:
            raise
        except Exception:
            raise CalendarProviderError(
                "Google Calendar could not initialize a secure connection.",
                code="session_failed",
            ) from None

    def _get_json(
        self, session: _Session, url: str, params: Mapping[str, object]
    ) -> dict[str, object]:
        for attempt in range(self.max_retries + 1):
            try:
                response = session.get(
                    url,
                    params=params,
                    timeout=self.request_timeout_seconds,
                )
            except Exception:
                if attempt < self.max_retries:
                    self.sleep(self._backoff_seconds(attempt, None))
                    continue
                raise CalendarProviderError(
                    "Google Calendar could not be reached.",
                    code="transport_error",
                ) from None
            try:
                payload = response.json()
            except Exception:
                payload = None
            try:
                status_code = int(response.status_code)
            except (TypeError, ValueError):
                raise CalendarProviderError(
                    "Google Calendar returned an invalid response.",
                    code="invalid_response",
                ) from None
            if 200 <= status_code < 300:
                if not isinstance(payload, dict):
                    raise CalendarProviderError(
                        "Google Calendar returned an invalid response.",
                        code="invalid_response",
                    )
                return payload
            if status_code == 401:
                self.authenticator.invalidate()
                raise CalendarAuthorizationRequiredError(
                    "Google Calendar authorization expired or was revoked; reconnect it.",
                    code="authorization_rejected",
                )
            rate_limited = status_code == 403 and self._error_reason(payload) in _RATE_LIMIT_REASONS
            retryable = status_code in _RETRYABLE_STATUS_CODES or rate_limited
            if retryable and attempt < self.max_retries:
                retry_after = self._retry_after(response.headers)
                self.sleep(self._backoff_seconds(attempt, retry_after))
                continue
            if status_code == 429 or rate_limited:
                raise CalendarRateLimitError(code="rate_limited")
            if status_code == 403:
                raise CalendarProviderError(
                    "Google Calendar denied the read-only request.",
                    code="permission_denied",
                )
            if status_code == 400:
                raise CalendarProviderError(
                    "Google Calendar rejected the event query.",
                    code="invalid_request",
                )
            if status_code == 404:
                raise CalendarProviderError(
                    "The selected Google calendar no longer exists or is unavailable.",
                    code="calendar_not_found",
                )
            if retryable:
                raise CalendarProviderError(
                    "Google Calendar is temporarily unavailable.",
                    code="provider_unavailable",
                )
            raise CalendarProviderError(
                "Google Calendar could not complete the read-only request.",
                code="provider_error",
            )
        raise AssertionError("unreachable retry state")

    @staticmethod
    def _items(payload: Mapping[str, object]) -> tuple[dict[str, object], ...]:
        raw_items = payload.get("items", [])
        if not isinstance(raw_items, list):
            raise CalendarProviderError(
                "Google Calendar returned an invalid response.",
                code="invalid_response",
            )
        return tuple(item for item in raw_items if isinstance(item, dict))

    @staticmethod
    def _next_page_token(payload: Mapping[str, object]) -> str | None:
        value = payload.get("nextPageToken")
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise CalendarProviderError(
                "Google Calendar returned an invalid pagination sequence.",
                code="invalid_page_token",
            )
        return value.strip()

    @staticmethod
    def _calendar_from_google(raw: Mapping[str, object]) -> CalendarInfo:
        return CalendarInfo(
            id=_required_string(raw.get("id"), "calendar id"),
            name=_required_string(
                raw.get("summaryOverride") or raw.get("summary"), "calendar name"
            ),
            description=_optional_string(raw.get("description")),
            timezone_name=_optional_string(raw.get("timeZone")),
            primary=_optional_bool(raw.get("primary"), "primary"),
            selected=_optional_bool(raw.get("selected"), "selected"),
            source="google",
        )

    @staticmethod
    def _event_from_google(
        calendar_id: str,
        calendar_name: str,
        raw: Mapping[str, object],
    ) -> CalendarEvent:
        start = _mapping(raw.get("start"), "event start")
        end = _mapping(raw.get("end"), "event end")
        timing: dict[str, object]
        if start.get("dateTime") is not None or end.get("dateTime") is not None:
            timing = {
                "starts_at": _parse_datetime(
                    start.get("dateTime"), "start.dateTime", start.get("timeZone")
                ),
                "ends_at": _parse_datetime(
                    end.get("dateTime"), "end.dateTime", end.get("timeZone")
                ),
            }
        else:
            timing = {
                "start_date": _parse_date(start.get("date"), "start.date"),
                "end_date_exclusive": _parse_date(end.get("date"), "end.date"),
            }
        original = raw.get("originalStartTime")
        recurrence: dict[str, object] = {}
        if original is not None:
            original_mapping = _mapping(original, "originalStartTime")
            if original_mapping.get("dateTime") is not None:
                recurrence["original_start_at"] = _parse_datetime(
                    original_mapping.get("dateTime"),
                    "originalStartTime.dateTime",
                    original_mapping.get("timeZone"),
                )
            elif original_mapping.get("date") is not None:
                recurrence["original_start_date"] = _parse_date(
                    original_mapping.get("date"), "originalStartTime.date"
                )
        updated = raw.get("updated")
        organizer_value = raw.get("organizer")
        organizer = (
            _mapping(organizer_value, "organizer")
            if organizer_value is not None
            else {}
        )
        return CalendarEvent(
            id=_required_string(raw.get("id"), "event id"),
            calendar_id=calendar_id,
            title=_optional_string(raw.get("summary")) or "Untitled event",
            calendar_name=calendar_name,
            description=_optional_string(raw.get("description")),
            location=_optional_string(raw.get("location")),
            status=_optional_string(raw.get("status")) or "confirmed",
            recurring_event_id=(
                _optional_string(raw.get("recurringEventId")) or None
            ),
            html_link=_optional_string(raw.get("htmlLink")),
            organizer_name=_optional_string(organizer.get("displayName")),
            organizer_email=_optional_string(organizer.get("email")),
            updated_at=(
                _parse_datetime(updated, "updated") if updated is not None else None
            ),
            invitation_response=_self_invitation_response(raw.get("attendees")),
            blocks_time=raw.get("transparency") != "transparent",
            source="google",
            **timing,
            **recurrence,
        )

    def _event_sort_key(self, event: CalendarEvent) -> tuple[datetime, int, str]:
        if event.all_day:
            starts_at = datetime.combine(
                event.start_date, datetime_time.min, tzinfo=self.timezone
            ).astimezone(UTC)
            all_day_rank = 0
        else:
            starts_at = event.starts_at
            all_day_rank = 1
        return starts_at, all_day_rank, event.title.casefold()

    @staticmethod
    def _aware(value: object, field_name: str) -> datetime:
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError(f"{field_name} must be a timezone-aware datetime")
        return value.astimezone(UTC)

    @staticmethod
    def _rfc3339(value: datetime) -> str:
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _error_reason(payload: object) -> str:
        if not isinstance(payload, dict):
            return ""
        error = payload.get("error")
        if not isinstance(error, dict):
            return ""
        errors = error.get("errors")
        if not isinstance(errors, list):
            return ""
        for item in errors:
            if isinstance(item, dict) and isinstance(item.get("reason"), str):
                return item["reason"]
        return ""

    @staticmethod
    def _retry_after(headers: Mapping[str, str]) -> float | None:
        value = headers.get("Retry-After") or headers.get("retry-after")
        if value is None:
            return None
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            return None
        return seconds if seconds >= 0 else None

    @staticmethod
    def _backoff_seconds(attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(retry_after, 32.0)
        return min(float(2**attempt), 8.0)


def _required_string(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be non-empty text")
    return value.strip()


def _optional_string(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Google Calendar text fields must contain text")
    return value.strip()


def _optional_bool(value: object, field_name: str) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a boolean")
    return value


def _self_invitation_response(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError("Google Calendar attendees must be a list")
    for attendee_value in value:
        attendee = _mapping(attendee_value, "attendee")
        if not _optional_bool(attendee.get("self"), "attendee.self"):
            continue
        response = _optional_string(attendee.get("responseStatus"))
        if not response:
            return None
        normalized = response.casefold()
        try:
            return {
                "accepted": "accepted",
                "tentative": "tentative",
                "declined": "declined",
                "needsaction": "needs_action",
            }[normalized]
        except KeyError as exc:
            raise ValueError(
                "Google Calendar attendee responseStatus is unsupported"
            ) from exc
    return None


def _mapping(value: object, field_name: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be a mapping")
    return value


def _parse_datetime(
    value: object,
    field_name: str,
    timezone_value: object = None,
) -> datetime:
    raw = _required_string(value, field_name)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an RFC3339 datetime") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        timezone_name = _required_string(
            timezone_value, f"{field_name} timeZone"
        )
        try:
            timezone = ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(
                f"{field_name} timeZone must be a valid IANA timezone"
            ) from None
        parsed = parsed.replace(tzinfo=timezone)
    return parsed


def _parse_date(value: object, field_name: str) -> date:
    raw = _required_string(value, field_name)
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO date") from exc


__all__ = [
    "GOOGLE_CALENDAR_READONLY_SCOPES",
    "GoogleCalendarAuthenticator",
    "GoogleCalendarReader",
]
