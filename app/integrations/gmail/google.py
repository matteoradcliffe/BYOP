from __future__ import annotations

import base64
import json
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from email.header import decode_header, make_header
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from app.integrations.email import (
    DEFAULT_EMAIL_LOOKBACK_DAYS,
    DEFAULT_EMAIL_RESULT_LIMIT,
    EmailAttachmentMetadata,
    EmailAuthorizationRequiredError,
    EmailConfigurationError,
    EmailMessage,
    EmailParticipant,
    EmailProviderError,
    EmailProviderStatus,
    EmailRateLimitError,
    EmailThread,
)
from app.integrations.email.reader import bounded_days, bounded_limit


GOOGLE_GMAIL_READONLY_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
)

_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
_MESSAGE_URL = _MESSAGES_URL + "/{message_id}"
_THREAD_URL = "https://gmail.googleapis.com/gmail/v1/users/me/threads/{thread_id}"
_RATE_LIMIT_REASONS = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}
)
_AUTHORIZATION_REASONS = frozenset(
    {"authError", "forbidden", "insufficientPermissions"}
)
_MAX_ENCODED_TEXT_BYTES = 350_000
_MAX_NORMALIZED_TEXT_CHARS = 50_000
_MAX_MIME_PARTS = 500
_MAX_ATTACHMENTS = 100
_MAX_PARTICIPANTS = 100


class _Credentials(Protocol):
    valid: bool
    expired: bool
    refresh_token: str | None
    scopes: Sequence[str] | None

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

    def json(self) -> object: ...


class _Session(Protocol):
    """Narrow transport deliberately exposes only HTTP GET."""

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, object],
        timeout: float,
    ) -> _Response: ...


class _GoogleDependencyUnavailable(RuntimeError):
    pass


class _RefreshRejected(RuntimeError):
    pass


class _DefaultAuthRuntime:
    """Lazy OAuth bridge so importing the app does not require Google packages."""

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
            raise _RefreshRejected from exc


class GoogleGmailAuthenticator:
    """Installed-desktop OAuth owner restricted to Gmail read-only access."""

    provider = "gmail"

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

    def status(self) -> EmailProviderStatus:
        if not self._installed_credentials_configured():
            return self._status(False, False, "Desktop OAuth credentials are not configured.")
        if not self.token_path.is_file():
            return self._status(True, False, "Gmail authorization is required.")
        try:
            credentials = self.runtime.load_credentials(
                self.token_path, GOOGLE_GMAIL_READONLY_SCOPES
            )
        except _GoogleDependencyUnavailable:
            return self._status(True, False, "Google authentication dependencies are missing.")
        except Exception:
            return self._status(True, False, "Stored Gmail authorization is invalid.")
        if not self._has_required_scopes(credentials):
            return self._status(
                True, False, "Stored Gmail authorization has insufficient permissions."
            )
        if bool(getattr(credentials, "valid", False)):
            return self._status(True, True, "Gmail read-only access is authorized.")
        if bool(getattr(credentials, "expired", False)) and bool(
            getattr(credentials, "refresh_token", None)
        ):
            return self._status(
                True, True, "Gmail authorization will refresh when needed."
            )
        return self._status(True, False, "Gmail authorization is required.")

    def authorize(self) -> EmailProviderStatus:
        self._require_installed_credentials()
        try:
            flow = self.runtime.create_installed_flow(
                self.credentials_path, GOOGLE_GMAIL_READONLY_SCOPES
            )
            credentials = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                open_browser=True,
                timeout_seconds=self.authorization_timeout_seconds,
            )
        except _GoogleDependencyUnavailable:
            raise EmailConfigurationError(
                "Google authentication dependencies are not installed.",
                code="dependencies_missing",
            ) from None
        except EmailProviderError:
            raise
        except Exception:
            raise EmailProviderError(
                "Gmail authorization did not complete.",
                code="authorization_failed",
            ) from None
        if not self._has_required_scopes(credentials):
            raise EmailAuthorizationRequiredError(
                "The required read-only Gmail permission was not granted.",
                code="insufficient_scopes",
            )
        self._persist_credentials(credentials)
        return self._status(True, True, "Gmail read-only access is authorized.")

    def credentials(self) -> _Credentials:
        self._require_installed_credentials()
        if not self.token_path.is_file():
            raise EmailAuthorizationRequiredError(code="authorization_required")
        try:
            credentials = self.runtime.load_credentials(
                self.token_path, GOOGLE_GMAIL_READONLY_SCOPES
            )
        except _GoogleDependencyUnavailable:
            raise EmailConfigurationError(
                "Google authentication dependencies are not installed.",
                code="dependencies_missing",
            ) from None
        except Exception:
            raise EmailAuthorizationRequiredError(
                "Stored Gmail authorization is invalid; reconnect it.",
                code="invalid_token",
            ) from None
        if not self._has_required_scopes(credentials):
            raise EmailAuthorizationRequiredError(
                "Stored Gmail authorization lacks the required permission.",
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
                raise EmailAuthorizationRequiredError(
                    "Gmail authorization expired or was revoked; reconnect it.",
                    code="refresh_rejected",
                ) from None
            except _GoogleDependencyUnavailable:
                raise EmailConfigurationError(
                    "Google authentication dependencies are not installed.",
                    code="dependencies_missing",
                ) from None
            except Exception:
                raise EmailProviderError(
                    "Gmail authorization could not be refreshed.",
                    code="refresh_failed",
                ) from None
            if not bool(getattr(credentials, "valid", False)):
                raise EmailAuthorizationRequiredError(
                    "Gmail authorization is no longer valid; reconnect it.",
                    code="refresh_invalid",
                )
            self._persist_credentials(credentials)
            return credentials
        raise EmailAuthorizationRequiredError(code="authorization_required")

    def invalidate(self) -> None:
        """Remove an unusable local token without any remote account mutation."""

        try:
            self.token_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _installed_credentials_configured(self) -> bool:
        try:
            self._read_installed_client_config()
        except EmailConfigurationError:
            return False
        return True

    def _require_installed_credentials(self) -> None:
        self._read_installed_client_config()

    def _read_installed_client_config(self) -> dict[str, object]:
        try:
            with self.credentials_path.open("r", encoding="utf-8") as handle:
                value = json.load(handle)
        except (OSError, json.JSONDecodeError):
            raise EmailConfigurationError(
                "Desktop OAuth credentials are not configured.",
                code="credentials_missing",
            ) from None
        installed = value.get("installed") if isinstance(value, dict) else None
        if not isinstance(installed, dict) or not all(
            isinstance(installed.get(key), str) and installed[key].strip()
            for key in ("client_id", "auth_uri", "token_uri")
        ):
            raise EmailConfigurationError(
                "The Google OAuth client must be configured as a Desktop app.",
                code="invalid_desktop_credentials",
            )
        return installed

    def _persist_credentials(self, credentials: _Credentials) -> None:
        try:
            serialized = credentials.to_json()
            json.loads(serialized)
        except Exception:
            raise EmailProviderError(
                "Gmail authorization could not be stored.",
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
            raise EmailProviderError(
                "Gmail authorization could not be stored securely.",
                code="token_store_failed",
            ) from None
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _has_required_scopes(credentials: _Credentials) -> bool:
        reported_scopes = getattr(credentials, "scopes", None)
        if reported_scopes is not None and set(reported_scopes) != set(
            GOOGLE_GMAIL_READONLY_SCOPES
        ):
            return False
        granted_scopes = getattr(credentials, "granted_scopes", None)
        if granted_scopes is not None and set(granted_scopes) != set(
            GOOGLE_GMAIL_READONLY_SCOPES
        ):
            return False
        has_scopes = getattr(credentials, "has_scopes", None)
        if callable(has_scopes):
            try:
                return bool(has_scopes(GOOGLE_GMAIL_READONLY_SCOPES))
            except Exception:
                return False
        scopes = set(getattr(credentials, "scopes", ()) or ())
        return set(GOOGLE_GMAIL_READONLY_SCOPES).issubset(scopes)

    @classmethod
    def _status(
        cls, configured: bool, authorized: bool, detail: str
    ) -> EmailProviderStatus:
        return EmailProviderStatus(cls.provider, configured, authorized, detail)


class GoogleGmailReader:
    """Bounded Gmail adapter using message and thread GET operations only."""

    def __init__(
        self,
        authenticator: GoogleGmailAuthenticator,
        *,
        session_factory: Callable[[_Credentials], _Session] | None = None,
        clock: Callable[[], datetime] | None = None,
        page_size: int = 50,
        max_pages: int = 20,
        request_timeout_seconds: float = 20.0,
    ) -> None:
        if not 1 <= page_size <= 100:
            raise ValueError("page_size must be between 1 and 100")
        if max_pages < 1:
            raise ValueError("max_pages must be positive")
        if request_timeout_seconds <= 0:
            raise ValueError("request_timeout_seconds must be positive")
        self.authenticator = authenticator
        self.session_factory = session_factory or self._authorized_session
        self.clock = clock or (lambda: datetime.now(UTC))
        self.page_size = page_size
        self.max_pages = max_pages
        self.request_timeout_seconds = request_timeout_seconds

    def list_messages(
        self,
        *,
        days: int = DEFAULT_EMAIL_LOOKBACK_DAYS,
        limit: int = DEFAULT_EMAIL_RESULT_LIMIT,
    ) -> tuple[EmailMessage, ...]:
        resolved_days = bounded_days(days)
        resolved_limit = bounded_limit(limit)
        cutoff = self._now() - timedelta(days=resolved_days)
        session = self._session()
        message_ids = self._list_message_ids(
            session, cutoff=cutoff, limit=resolved_limit
        )
        messages: list[EmailMessage] = []
        for message_id in message_ids:
            try:
                payload = self._get_json(
                    session,
                    _MESSAGE_URL.format(message_id=quote(message_id, safe="")),
                    {"format": "full"},
                    not_found_code="message_not_found",
                )
            except EmailProviderError as exc:
                if exc.code == "message_not_found":
                    continue
                raise
            try:
                message = _message_from_google(payload)
            except (TypeError, ValueError):
                continue
            if message.received_at >= cutoff and "inbox" in message.labels:
                messages.append(message)
        return tuple(
            sorted(
                messages,
                key=lambda message: (
                    message.received_at,
                    message.provider_message_id,
                ),
                reverse=True,
            )[:resolved_limit]
        )

    def list_starred_messages(self, *, limit: int = 100) -> tuple[EmailMessage, ...]:
        resolved_limit = bounded_limit(limit)
        session = self._session()
        message_ids = self._list_message_ids(
            session, cutoff=None, limit=resolved_limit, label_id="STARRED"
        )
        messages: list[EmailMessage] = []
        for message_id in message_ids:
            try:
                payload = self._get_json(
                    session,
                    _MESSAGE_URL.format(message_id=quote(message_id, safe="")),
                    {"format": "full"},
                    not_found_code="message_not_found",
                )
            except EmailProviderError as exc:
                if exc.code == "message_not_found":
                    continue
                raise
            try:
                message = _message_from_google(payload)
            except (TypeError, ValueError):
                continue
            if "starred" in message.labels:
                messages.append(message)
        return tuple(sorted(
            messages,
            key=lambda message: (message.received_at, message.provider_message_id),
            reverse=True,
        )[:resolved_limit])

    def get_message(self, message_id: str) -> EmailMessage:
        normalized = _resource_id(message_id, "message_id")
        payload = self._get_json(
            self._session(),
            _MESSAGE_URL.format(message_id=quote(normalized, safe="")),
            {"format": "full"},
            not_found_code="message_not_found",
        )
        try:
            return _message_from_google(payload)
        except (TypeError, ValueError):
            raise EmailProviderError(
                "Gmail returned an invalid message response.",
                code="invalid_message_response",
            ) from None

    def get_thread(self, thread_id: str) -> EmailThread:
        normalized = _resource_id(thread_id, "thread_id")
        payload = self._get_json(
            self._session(),
            _THREAD_URL.format(thread_id=quote(normalized, safe="")),
            {"format": "full"},
            not_found_code="thread_not_found",
        )
        raw_messages = payload.get("messages")
        if not isinstance(raw_messages, list):
            raise EmailProviderError(
                "Gmail returned an invalid thread response.",
                code="invalid_thread_response",
            )
        messages: list[EmailMessage] = []
        for raw in raw_messages[:100]:
            if not isinstance(raw, dict):
                continue
            try:
                messages.append(
                    _message_from_google(raw, default_thread_id=normalized)
                )
            except (TypeError, ValueError):
                continue
        try:
            return EmailThread(
                provider_thread_id=normalized,
                messages=tuple(messages),
                source="gmail",
            )
        except ValueError:
            raise EmailProviderError(
                "Gmail returned an invalid thread response.",
                code="invalid_thread_response",
            ) from None

    def _list_message_ids(
        self,
        session: _Session,
        *,
        cutoff: datetime | None,
        limit: int,
        label_id: str = "INBOX",
    ) -> tuple[str, ...]:
        message_ids: list[str] = []
        seen_ids: set[str] = set()
        page_token: str | None = None
        seen_tokens: set[str] = set()
        for _ in range(self.max_pages):
            remaining = limit - len(message_ids)
            if remaining <= 0:
                break
            params: dict[str, object] = {
                "labelIds": label_id,
                "maxResults": min(self.page_size, remaining),
                "includeSpamTrash": False,
            }
            if cutoff is not None:
                params["q"] = f"after:{int(cutoff.timestamp())}"
            if page_token is not None:
                params["pageToken"] = page_token
            payload = self._get_json(session, _MESSAGES_URL, params)
            raw_messages = payload.get("messages", [])
            if not isinstance(raw_messages, list):
                raise EmailProviderError(
                    "Gmail returned an invalid message list.",
                    code="invalid_message_list",
                )
            for raw in raw_messages:
                if not isinstance(raw, dict):
                    continue
                raw_id = raw.get("id")
                try:
                    message_id = _resource_id(raw_id, "message id")
                except ValueError:
                    continue
                if message_id in seen_ids:
                    continue
                seen_ids.add(message_id)
                message_ids.append(message_id)
                if len(message_ids) >= limit:
                    break
            next_token = payload.get("nextPageToken")
            if next_token is None or len(message_ids) >= limit:
                break
            if not isinstance(next_token, str) or not next_token.strip():
                raise EmailProviderError(
                    "Gmail returned an invalid pagination sequence.",
                    code="invalid_page_token",
                )
            next_token = next_token.strip()
            if next_token in seen_tokens:
                raise EmailProviderError(
                    "Gmail returned an invalid pagination sequence.",
                    code="repeated_page_token",
                )
            seen_tokens.add(next_token)
            page_token = next_token
        else:
            raise EmailProviderError(
                "Gmail exceeded the safe pagination limit.",
                code="pagination_limit",
            )
        return tuple(message_ids)

    def _session(self) -> _Session:
        credentials = self.authenticator.credentials()
        try:
            return self.session_factory(credentials)
        except _GoogleDependencyUnavailable:
            raise EmailConfigurationError(
                "Google authentication dependencies are not installed.",
                code="dependencies_missing",
            ) from None
        except Exception:
            raise EmailProviderError(
                "Gmail could not initialize a secure connection.",
                code="session_failed",
            ) from None

    def _get_json(
        self,
        session: _Session,
        url: str,
        params: Mapping[str, object],
        *,
        not_found_code: str = "resource_not_found",
    ) -> dict[str, object]:
        try:
            response = session.get(
                url,
                params=params,
                timeout=self.request_timeout_seconds,
            )
        except Exception:
            raise EmailProviderError(
                "Gmail could not be reached.", code="transport_error"
            ) from None
        try:
            status_code = int(response.status_code)
        except (AttributeError, TypeError, ValueError):
            raise EmailProviderError(
                "Gmail returned an invalid response.", code="invalid_response"
            ) from None
        try:
            payload = response.json()
        except Exception:
            raise EmailProviderError(
                "Gmail returned an invalid response.", code="invalid_response"
            ) from None
        if status_code == 401:
            self.authenticator.invalidate()
            raise EmailAuthorizationRequiredError(
                "Gmail authorization expired or was revoked; reconnect it.",
                code="authorization_rejected",
            )
        reason = _error_reason(payload)
        if status_code == 429 or reason in _RATE_LIMIT_REASONS:
            raise EmailRateLimitError(code="rate_limited")
        if status_code == 403 and reason in _AUTHORIZATION_REASONS:
            raise EmailAuthorizationRequiredError(
                "Gmail authorization lacks the required read-only permission.",
                code="authorization_rejected",
            )
        if status_code in {404, 410}:
            raise EmailProviderError(
                "The requested Gmail item is no longer available.",
                code=not_found_code,
            )
        if status_code >= 400:
            raise EmailProviderError(
                "Gmail returned an unsuccessful response.",
                code="provider_response_error",
            )
        if not isinstance(payload, dict):
            raise EmailProviderError(
                "Gmail returned an invalid response.", code="invalid_response"
            )
        return payload

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("email reader clock must be timezone-aware")
        return value.astimezone(UTC)

    @staticmethod
    def _authorized_session(credentials: _Credentials) -> _Session:
        try:
            from google.auth.transport.requests import AuthorizedSession
        except ImportError as exc:
            raise _GoogleDependencyUnavailable from exc
        return AuthorizedSession(credentials)  # type: ignore[arg-type,return-value]


def _message_from_google(
    raw: Mapping[str, object], *, default_thread_id: str | None = None
) -> EmailMessage:
    message_id = _resource_id(raw.get("id"), "message id")
    thread_value = raw.get("threadId", default_thread_id)
    thread_id = (
        _resource_id(thread_value, "thread id") if thread_value is not None else None
    )
    payload = raw.get("payload")
    if not isinstance(payload, dict):
        raise ValueError("Gmail message payload must be a mapping")
    headers = _headers(payload)
    from_values = _participants(headers.get("from", ""))
    labels = raw.get("labelIds", ())
    if isinstance(labels, str) or not isinstance(labels, (list, tuple)):
        raise ValueError("Gmail labels must be a sequence")
    plain_text, attachments = _content_metadata(payload)
    snippet = raw.get("snippet", "")
    if not isinstance(snippet, str):
        raise ValueError("Gmail snippet must be text")
    return EmailMessage(
        provider_message_id=message_id,
        provider_thread_id=thread_id,
        subject=_decoded_header(headers.get("subject", "")),
        received_at=_received_at(raw, headers),
        sender=from_values[0] if from_values else None,
        recipients=_participants(headers.get("to", "")),
        cc=_participants(headers.get("cc", "")),
        snippet=snippet,
        plain_text=plain_text,
        labels=tuple(labels),
        attachments=attachments,
        source="gmail",
    )


def _headers(payload: Mapping[str, object]) -> dict[str, str]:
    raw_headers = payload.get("headers", [])
    if not isinstance(raw_headers, list):
        raise ValueError("Gmail headers must be a list")
    values: dict[str, list[str]] = {}
    for raw in raw_headers:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        value = raw.get("value")
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        normalized_name = name.strip().casefold()
        if normalized_name:
            values.setdefault(normalized_name, []).append(value)
    return {name: ", ".join(items) for name, items in values.items()}


def _participants(value: str) -> tuple[EmailParticipant, ...]:
    participants: list[EmailParticipant] = []
    seen: set[str] = set()
    for name, address in getaddresses([value]):
        normalized_address = address.strip()
        if not normalized_address or normalized_address.casefold() in seen:
            continue
        try:
            participant = EmailParticipant(
                normalized_address, _decoded_header(name)
            )
        except ValueError:
            continue
        seen.add(participant.address)
        participants.append(participant)
        if len(participants) >= _MAX_PARTICIPANTS:
            break
    return tuple(participants)


def _received_at(
    raw: Mapping[str, object], headers: Mapping[str, str]
) -> datetime:
    internal_date = raw.get("internalDate")
    if isinstance(internal_date, str) and internal_date.isdigit():
        milliseconds = int(internal_date)
    elif isinstance(internal_date, int) and not isinstance(internal_date, bool):
        milliseconds = internal_date
    else:
        milliseconds = -1
    if milliseconds >= 0:
        try:
            return datetime.fromtimestamp(milliseconds / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError):
            pass
    date_header = headers.get("date")
    if date_header:
        try:
            parsed = parsedate_to_datetime(date_header)
        except (TypeError, ValueError, OverflowError):
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
    raise ValueError("Gmail message does not contain a valid received time")


def _content_metadata(
    payload: Mapping[str, object],
) -> tuple[str, tuple[EmailAttachmentMetadata, ...]]:
    text_parts: list[str] = []
    attachments: list[EmailAttachmentMetadata] = []
    text_characters = 0
    parts_seen = 0
    pending: list[Mapping[str, object]] = [payload]
    while pending and parts_seen < _MAX_MIME_PARTS:
        part = pending.pop()
        parts_seen += 1
        mime_value = part.get("mimeType", "application/octet-stream")
        mime_type = (
            mime_value.strip().casefold()
            if isinstance(mime_value, str) and mime_value.strip()
            else "application/octet-stream"
        )
        filename_value = part.get("filename", "")
        filename = filename_value if isinstance(filename_value, str) else ""
        body_value = part.get("body", {})
        body = body_value if isinstance(body_value, dict) else {}
        attachment_value = body.get("attachmentId")
        attachment_id = (
            attachment_value.strip()
            if isinstance(attachment_value, str) and attachment_value.strip()
            else None
        )
        disposition = _part_header(part, "content-disposition").casefold()
        is_attachment = bool(
            filename
            or attachment_id
            or disposition.startswith("attachment")
        )
        if is_attachment:
            size_value = body.get("size")
            size = (
                size_value
                if isinstance(size_value, int)
                and not isinstance(size_value, bool)
                and size_value >= 0
                else None
            )
            if len(attachments) < _MAX_ATTACHMENTS:
                attachments.append(
                    EmailAttachmentMetadata(
                        filename=filename,
                        mime_type=mime_type,
                        size_bytes=size,
                        provider_attachment_id=attachment_id,
                        inline=disposition.startswith("inline"),
                    )
                )
            continue
        if mime_type == "text/plain" and text_characters < _MAX_NORMALIZED_TEXT_CHARS:
            decoded = _decode_body_data(
                body.get("data"),
                max_characters=_MAX_NORMALIZED_TEXT_CHARS - text_characters,
            )
            if decoded:
                text_parts.append(decoded)
                text_characters += len(decoded)
        child_values = part.get("parts", [])
        if isinstance(child_values, list):
            pending.extend(
                child for child in reversed(child_values) if isinstance(child, dict)
            )
    return "\n\n".join(text_parts), tuple(attachments)


def _part_header(part: Mapping[str, object], wanted: str) -> str:
    raw_headers = part.get("headers", [])
    if not isinstance(raw_headers, list):
        return ""
    for raw in raw_headers:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        value = raw.get("value")
        if (
            isinstance(name, str)
            and name.strip().casefold() == wanted
            and isinstance(value, str)
        ):
            return value.strip()
    return ""


def _decode_body_data(value: object, *, max_characters: int) -> str:
    if not isinstance(value, str) or not value or len(value) > _MAX_ENCODED_TEXT_BYTES:
        return ""
    try:
        encoded = value.encode("ascii")
        padding = b"=" * (-len(encoded) % 4)
        decoded = base64.b64decode(
            encoded + padding,
            altchars=b"-_",
            validate=True,
        )
    except (UnicodeEncodeError, ValueError):
        return ""
    return decoded.decode("utf-8", errors="replace")[:max_characters]


def _decoded_header(value: str) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (LookupError, UnicodeError, ValueError):
        return value


def _resource_id(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = value.strip()
    if (
        not normalized
        or len(normalized) > 500
        or any(character < " " for character in normalized)
    ):
        raise ValueError(f"{field_name} is invalid")
    return normalized


def _error_reason(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    if not isinstance(error, dict):
        return ""
    errors = error.get("errors")
    if isinstance(errors, list):
        for item in errors:
            if isinstance(item, dict) and isinstance(item.get("reason"), str):
                return item["reason"]
    status = error.get("status")
    return status if isinstance(status, str) else ""


__all__ = [
    "GOOGLE_GMAIL_READONLY_SCOPES",
    "GoogleGmailAuthenticator",
    "GoogleGmailReader",
]
