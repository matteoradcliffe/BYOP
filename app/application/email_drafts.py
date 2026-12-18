from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from app.modules.email.models import (
    EmailActionItem,
    EmailClassification,
    EmailLabel,
    StoredEmailMessage,
)


@dataclass(frozen=True, slots=True)
class DraftSuggestionContent:
    intended_recipient: str
    subject: str
    body_text: str
    rationale: str

    def __post_init__(self) -> None:
        recipient = " ".join(self.intended_recipient.split()).strip()
        subject = " ".join(self.subject.split()).strip()
        body = self.body_text.strip()
        rationale = " ".join(self.rationale.split()).strip()
        if not recipient or "@" not in recipient:
            raise ValueError("a local draft suggestion requires a recipient address")
        if not subject or not body or not rationale:
            raise ValueError("local draft suggestion content cannot be empty")
        object.__setattr__(self, "intended_recipient", recipient.casefold()[:320])
        object.__setattr__(self, "subject", subject[:500])
        object.__setattr__(self, "body_text", body[:5000])
        object.__setattr__(self, "rationale", rationale[:1000])


class DraftGenerator(Protocol):
    """Replaceable local text generator with no provider mutation capability."""

    def generate(
        self,
        message: StoredEmailMessage,
        *,
        classifications: Sequence[EmailClassification] = (),
        actions: Sequence[EmailActionItem] = (),
    ) -> DraftSuggestionContent: ...


class DeterministicDraftGenerator:
    """Build a conservative review-first reply suggestion entirely in memory."""

    def generate(
        self,
        message: StoredEmailMessage,
        *,
        classifications: Sequence[EmailClassification] = (),
        actions: Sequence[EmailActionItem] = (),
    ) -> DraftSuggestionContent:
        if not isinstance(message, StoredEmailMessage) or message.id is None:
            raise ValueError("a persisted email message is required")
        if not message.sender_address:
            raise ValueError("the source email has no reply recipient")
        labels = {
            item.label
            for item in classifications
            if isinstance(item, EmailClassification)
        }
        action_values = tuple(
            item for item in actions if isinstance(item, EmailActionItem)
        )
        if EmailLabel.ACCOUNT_SECURITY in labels:
            raise ValueError(
                "Local draft suggestions are disabled for account-security "
                "messages; inspect the known service directly."
            )
        greeting = _greeting(message.sender_name)
        paragraph, label = _paragraph(labels, action_values)
        subject = message.subject.strip()
        if not subject:
            subject = "Your message"
        if not subject.casefold().startswith("re:"):
            subject = f"Re: {subject}"
        action_note = _action_note(action_values)
        body = (
            f"{greeting}\n\n"
            f"{paragraph}{action_note}\n\n"
            "Best"
        )
        return DraftSuggestionContent(
            intended_recipient=message.sender_address,
            subject=subject,
            body_text=body,
            rationale=(
                f"Deterministic {label} template based on retained metadata and "
                "open local action context; review and edit before manual use."
            ),
        )


def _greeting(sender_name: str | None) -> str:
    if not sender_name:
        return "Hello,"
    first = " ".join(sender_name.split()).strip().split(" ", 1)[0]
    safe = "".join(character for character in first if character.isalnum() or character in "'-")
    return f"Hello {safe}," if safe else "Hello,"


def _paragraph(
    labels: set[EmailLabel], actions: Sequence[EmailActionItem]
) -> tuple[str, str]:
    if EmailLabel.CAREER in labels:
        return (
            "Thank you for reaching out. I appreciate the opportunity and am "
            "reviewing the requested next steps.",
            "Career",
        )
    if EmailLabel.SCHOOL in labels:
        return (
            "Thank you for the update. I am reviewing the course request and its "
            "stated timing.",
            "School",
        )
    if EmailLabel.SHPE in labels:
        return (
            "Thank you for the SHPE update. I am reviewing the requested event or "
            "chapter next step.",
            "SHPE",
        )
    if actions:
        return (
            "Thank you for your message. I am reviewing the requested action and "
            "will follow up with the relevant information.",
            "action",
        )
    return (
        "Thank you for your message. I have received it and am reviewing the details.",
        "general",
    )


def _action_note(actions: Sequence[EmailActionItem]) -> str:
    pending = tuple(item for item in actions if item.status.value == "pending")
    if not pending:
        return ""
    first = pending[0]
    if first.deadline_text:
        return (
            " I noted the timing stated in your message and will confirm the "
            "details after reviewing it."
        )
    return " I will confirm the requested next step after reviewing it."


__all__ = [
    "DeterministicDraftGenerator",
    "DraftGenerator",
    "DraftSuggestionContent",
]
