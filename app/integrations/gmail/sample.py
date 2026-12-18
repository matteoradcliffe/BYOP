from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

from app.integrations.email import (
    DEFAULT_EMAIL_LOOKBACK_DAYS,
    DEFAULT_EMAIL_RESULT_LIMIT,
    EmailAttachmentMetadata,
    EmailMessage,
    EmailParticipant,
    EmailProviderStatus,
    EmailThread,
)
from app.integrations.email.reader import bounded_days, bounded_limit


class SampleEmailAuthenticator:
    """Always-available authenticator for the offline sample provider."""

    provider = "sample"

    def status(self) -> EmailProviderStatus:
        return EmailProviderStatus(
            provider=self.provider,
            credentials_configured=True,
            authorized=True,
            detail="Offline sample email is available.",
        )

    def authorize(self) -> EmailProviderStatus:
        return self.status()


class SampleEmailReader:
    """Deterministic offline reader for safe demos and provider-independent tests."""

    def __init__(
        self,
        messages: Sequence[EmailMessage] | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.clock = clock or (lambda: datetime(2026, 1, 8, 17, 0, tzinfo=UTC))
        now = self._now()
        self.messages = tuple(messages) if messages is not None else _sample_messages(now)

    def list_messages(
        self,
        *,
        days: int = DEFAULT_EMAIL_LOOKBACK_DAYS,
        limit: int = DEFAULT_EMAIL_RESULT_LIMIT,
    ) -> tuple[EmailMessage, ...]:
        resolved_days = bounded_days(days)
        resolved_limit = bounded_limit(limit)
        cutoff = self._now() - timedelta(days=resolved_days)
        return tuple(
            sorted(
                (message for message in self.messages if message.received_at >= cutoff),
                key=lambda message: (
                    message.received_at,
                    message.provider_message_id,
                ),
                reverse=True,
            )[:resolved_limit]
        )

    def get_message(self, message_id: str) -> EmailMessage:
        normalized = _sample_id(message_id, "message_id")
        for message in self.messages:
            if message.provider_message_id == normalized:
                return message
        raise LookupError(f"Sample email message {normalized!r} was not found")

    def list_starred_messages(self, *, limit: int = 100) -> tuple[EmailMessage, ...]:
        resolved_limit = bounded_limit(limit)
        return tuple(
            sorted(
                (message for message in self.messages if "starred" in message.labels),
                key=lambda message: (message.received_at, message.provider_message_id),
                reverse=True,
            )[:resolved_limit]
        )

    def get_thread(self, thread_id: str) -> EmailThread:
        normalized = _sample_id(thread_id, "thread_id")
        messages = tuple(
            message
            for message in self.messages
            if message.provider_thread_id == normalized
        )
        if not messages:
            raise LookupError(f"Sample email thread {normalized!r} was not found")
        return EmailThread(
            provider_thread_id=normalized,
            messages=messages,
            source="sample",
        )

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("sample email clock must be timezone-aware")
        return value.astimezone(UTC)


SampleGmailReader = SampleEmailReader


def _sample_messages(now: datetime) -> tuple[EmailMessage, ...]:
    recipient = EmailParticipant("owner@example.test", "Sample Owner")
    return (
        EmailMessage(
            provider_message_id="sample-informational",
            provider_thread_id="sample-thread-recruiter",
            subject="Scheduling portal announcement",
            sender=EmailParticipant(
                "recruiting@careers.example.test", "Example Recruiting"
            ),
            recipients=(recipient,),
            received_at=now - timedelta(days=5),
            snippet="A routine informational announcement; no action is needed.",
            plain_text=(
                "Announcement: the synthetic scheduling portal will be unavailable "
                "for maintenance. No action is needed."
            ),
            labels=("inbox",),
            source="sample",
        ),
        EmailMessage(
            provider_message_id="sample-recruiter-interview",
            provider_thread_id="sample-thread-recruiter",
            subject="Interview request: Software Engineering Internship",
            sender=EmailParticipant(
                "recruiting@careers.example.test", "Example Recruiting"
            ),
            recipients=(recipient,),
            received_at=now - timedelta(hours=1),
            snippet="Please reply with your interview availability by tomorrow.",
            plain_text=(
                "Action requested: reply with two interview time options by "
                "tomorrow at 5 PM."
            ),
            labels=("inbox", "important", "starred"),
            source="sample",
        ),
        EmailMessage(
            provider_message_id="sample-school-deadline",
            provider_thread_id="sample-thread-school",
            subject="Action required: certification application due Friday",
            sender=EmailParticipant(
                "registrar@university.example.test", "Example University Registrar"
            ),
            recipients=(recipient,),
            received_at=now - timedelta(days=1),
            snippet="Submit the certification application before Friday's deadline.",
            plain_text=(
                "School deadline: submit your certification application by Friday "
                "at 11:59 PM. Review the attached checklist metadata."
            ),
            labels=("important", "starred"),
            attachments=(
                EmailAttachmentMetadata(
                    filename="certification-checklist.pdf",
                    mime_type="application/pdf",
                    size_bytes=2048,
                    provider_attachment_id="sample-school-attachment-reference",
                ),
            ),
            source="sample",
        ),
        EmailMessage(
            provider_message_id="sample-shpe-confirmation",
            provider_thread_id="sample-thread-shpe",
            subject="SHPE chapter meeting confirmed",
            sender=EmailParticipant(
                "president@chapter.example.test", "Example SHPE Chapter"
            ),
            recipients=(recipient,),
            received_at=now - timedelta(days=2),
            snippet="Your SHPE leadership meeting is confirmed for Thursday.",
            plain_text=(
                "Confirmation: the SHPE leadership meeting is scheduled for "
                "Thursday at 6 PM. No reply is required."
            ),
            labels=("inbox",),
            source="sample",
        ),
        EmailMessage(
            provider_message_id="sample-security-warning",
            provider_thread_id="sample-thread-security",
            subject="Security warning: review a new account sign-in",
            sender=EmailParticipant(
                "security@accounts.example.test", "Example Account Security"
            ),
            recipients=(recipient,),
            received_at=now - timedelta(hours=6),
            snippet="Review this sign-in and secure the account if it was not you.",
            plain_text=(
                "Urgent security action: review the new sign-in. If you do not "
                "recognize it, secure your account immediately."
            ),
            labels=("inbox", "important"),
            source="sample",
        ),
        EmailMessage(
            provider_message_id="sample-newsletter",
            provider_thread_id="sample-thread-newsletter",
            subject="Weekly engineering opportunities newsletter",
            sender=EmailParticipant(
                "digest@newsletter.example.test", "Example Engineering Digest"
            ),
            recipients=(recipient,),
            received_at=now - timedelta(days=3),
            snippet="This week's optional engineering news and opportunities.",
            plain_text=(
                "Newsletter: browse this week's engineering articles, events, and "
                "optional opportunities. No action is required."
            ),
            labels=("inbox", "category_updates"),
            source="sample",
        ),
    )


def _sample_id(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} cannot be empty")
    return value.strip()


__all__ = [
    "SampleEmailAuthenticator",
    "SampleEmailReader",
    "SampleGmailReader",
]
