from __future__ import annotations

from typing import Protocol

from .models import EmailMessage, EmailProviderStatus, EmailThread


DEFAULT_EMAIL_LOOKBACK_DAYS = 7
DEFAULT_EMAIL_RESULT_LIMIT = 50
MAX_EMAIL_LOOKBACK_DAYS = 30
MAX_EMAIL_RESULTS = 100


class EmailStatusProvider(Protocol):
    def status(self) -> EmailProviderStatus: ...


class EmailAuthenticator(EmailStatusProvider, Protocol):
    def authorize(self) -> EmailProviderStatus: ...


class EmailReader(Protocol):
    def list_messages(
        self,
        *,
        days: int = DEFAULT_EMAIL_LOOKBACK_DAYS,
        limit: int = DEFAULT_EMAIL_RESULT_LIMIT,
    ) -> tuple[EmailMessage, ...]: ...

    def list_starred_messages(
        self,
        *,
        limit: int = MAX_EMAIL_RESULTS,
    ) -> tuple[EmailMessage, ...]: ...

    def get_message(self, message_id: str) -> EmailMessage: ...

    def get_thread(self, thread_id: str) -> EmailThread: ...


def bounded_days(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("days must be an integer")
    if not 1 <= value <= MAX_EMAIL_LOOKBACK_DAYS:
        raise ValueError(f"days must be from 1 to {MAX_EMAIL_LOOKBACK_DAYS}")
    return value


def bounded_limit(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer")
    if not 1 <= value <= MAX_EMAIL_RESULTS:
        raise ValueError(f"limit must be from 1 to {MAX_EMAIL_RESULTS}")
    return value


__all__ = [
    "DEFAULT_EMAIL_LOOKBACK_DAYS",
    "DEFAULT_EMAIL_RESULT_LIMIT",
    "EmailAuthenticator",
    "EmailReader",
    "EmailStatusProvider",
    "MAX_EMAIL_LOOKBACK_DAYS",
    "MAX_EMAIL_RESULTS",
    "bounded_days",
    "bounded_limit",
]
