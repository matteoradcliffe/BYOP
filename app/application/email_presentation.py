from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.commands import CommandResponse
from app.integrations.email import EmailProviderStatus
from app.modules.email.models import EmailClassification, LocalDraftSuggestion

from .email import (
    EmailActionView,
    EmailCleanupResult,
    EmailDigest,
    EmailMessageView,
    EmailServiceStatus,
    EmailSyncResult,
)


def render_email_digest(digest: EmailDigest) -> CommandResponse:
    blocks = ["**Email Digest**"]
    if digest.actionable:
        blocks.append(
            "**Needs action**\n"
            + "\n".join(
                _message_line(view, digest.timezone_name, actionable=True)
                for view in digest.actionable
            )
        )
    if digest.informational:
        blocks.append(
            "**Informational**\n"
            + "\n".join(
                _message_line(view, digest.timezone_name, actionable=False)
                for view in digest.informational
            )
        )
    if len(blocks) == 1:
        blocks.append(
            "No retained email metadata is available. Run `python main.py email sync` "
            "after read-only Gmail setup, or use `--sample` for an offline demo."
        )
    return CommandResponse(tuple(blocks))


def render_email_actions(
    actions: Sequence[EmailActionView], *, timezone_name: str, today: date
) -> CommandResponse:
    values = tuple(actions)
    if not values:
        return CommandResponse(
            ("**Email Actions**", "No open email action items were found.")
        )
    groups: dict[str, list[str]] = {
        "Overdue": [],
        "Due today": [],
        "Upcoming": [],
        "Undated": [],
    }
    timezone = ZoneInfo(timezone_name)
    for view in values:
        due = _action_date(view, timezone)
        if due is None:
            heading = "Undated"
        elif due < today:
            heading = "Overdue"
        elif due == today:
            heading = "Due today"
        else:
            heading = "Upcoming"
        groups[heading].append(_action_line(view, timezone_name))
    blocks = ["**Email Actions**"]
    blocks.extend(
        f"**{heading}**\n" + "\n".join(lines)
        for heading, lines in groups.items()
        if lines
    )
    return CommandResponse(tuple(blocks))


def render_email_status(
    status: EmailServiceStatus | EmailProviderStatus,
    *,
    enabled: bool,
) -> CommandResponse:
    if isinstance(status, EmailServiceStatus):
        provider = status.provider_status
        retention = f"{status.retention_days} days"
        body_retention = "No" if not status.retain_full_body else "Yes"
        last_sync = (
            "Never"
            if status.last_successful_sync_at is None
            else status.last_successful_sync_at.strftime("%Y-%m-%d %H:%M UTC")
        )
    else:
        provider = status
        retention = "Not active"
        body_retention = "No"
        last_sync = "Never"
    lines = (
        f"Module: {'Enabled' if enabled else 'Disabled'}",
        f"Provider: {_label(provider.provider)}",
        "OAuth credentials: "
        + ("Configured" if provider.credentials_configured else "Not configured"),
        f"Authorization: {'Authorized' if provider.authorized else 'Not authorized'}",
        f"Local metadata retention: {retention}",
        f"Full message bodies retained: {body_retention}",
        f"Last successful local sync: {last_sync}",
    )
    return CommandResponse(("**Email Status**", "\n".join(lines)))


def render_email_authorization(status: EmailProviderStatus) -> CommandResponse:
    if status.authorized:
        detail = "Gmail read-only authorization completed locally."
    else:
        detail = "Gmail read-only authorization did not complete."
    return CommandResponse(
        (
            "**Email Authorization**",
            detail,
            "Personal Ops can read bounded mail only; it has no Gmail write path.",
        )
    )


def render_email_sync(result: EmailSyncResult) -> CommandResponse:
    lines = (
        f"Provider: {_label(result.provider)}",
        f"Window: {result.lookback_days} days (cap {result.message_cap})",
        f"Discovered: {result.discovered}",
        f"New: {result.created}",
        f"Already known: {result.already_known}",
        f"Processed: {result.processed}",
        f"New actions: {result.actions_created}",
        f"New associations: {result.associations_created}",
        f"Association enrichments skipped safely: {result.association_failures}",
        f"Old metadata pruned for local cap: {result.pruned_for_limit}",
    )
    return CommandResponse(
        (
            "**Email Sync Complete**",
            "\n".join(lines),
            "Read-only bounded synchronization; no mailbox state was changed.",
        )
    )


def render_email_cleanup(result: EmailCleanupResult) -> CommandResponse:
    return CommandResponse(
        (
            "**Email Local Cleanup Complete**",
            (
                f"Expired local message metadata removed: {result.expired_messages_removed}\n"
                f"Excess local message metadata removed: {result.excess_messages_removed}\n"
                f"Total local records removed: {result.total_removed}"
            ),
            "Gmail was not contacted and no Gmail messages were deleted.",
        )
    )


def render_email_draft(
    draft: LocalDraftSuggestion, *, action: str = "suggestion"
) -> CommandResponse:
    body = _multiline(draft.body_text, 5000)
    lines = (
        f"Local draft #{draft.id} - {_label(draft.status.value)}",
        f"Source retained email: #{draft.source_message_id}",
        f"Intended recipient: {_plain(draft.intended_recipient, 320)}",
        f"Subject: {_text(draft.subject, 500)}",
        f"Rationale: {_text(draft.rationale, 1000) if draft.rationale else 'Review requested'}",
    )
    return CommandResponse(
        (
            f"**Email Local Draft {_text(action, 60)}**",
            "\n".join(lines),
            f"**Body suggestion**\n{body}",
            "Local review record only. Personal Ops did not create a Gmail draft "
            "or transmit email.",
        )
    )


def _message_line(
    view: EmailMessageView, timezone_name: str, *, actionable: bool
) -> str:
    message = view.message
    category = _classification_label(view.classifications)
    subject = _text(message.subject or "(No subject)", 180)
    line = f"- #{message.id} **{subject}** - {category} - Importance {view.importance}/5"
    if actionable:
        action = next(iter(view.actions), None)
        if action is not None:
            line += f"\n  Action: {_text(action.title, 220)}"
            deadline = _deadline(action.deadline_at, action.deadline_date, timezone_name)
            if deadline:
                line += f" - {deadline}"
            elif action.deadline_text:
                line += f" - Stated deadline: {_text(action.deadline_text, 120)}"
            line += f"\n  Reason: {_text(action.evidence, 300)}"
    else:
        if message.snippet:
            line += f"\n  {_text(message.snippet, 220)}"
        reason = _classification_reason(view.classifications)
        if reason:
            line += f"\n  Reason: {_text(reason, 300)}"
    if view.associations:
        associations = ", ".join(
            f"{_label(item.module.value)} {item.entity_type} #{item.entity_id} "
            f"({round(item.confidence * 100)}%)"
            for item in view.associations[:3]
        )
        line += f"\n  Associated: {associations}"
    if any(item.label.value == "account_security" for item in view.classifications):
        line += "\n  Inspect the known account directly; do not use message links."
    return line


def _action_line(view: EmailActionView, timezone_name: str) -> str:
    action = view.action
    subject = _text(view.message.subject or "(No subject)", 160)
    line = (
        f"- #{action.id} **{_text(action.title, 220)}**\n"
        f"  Source: retained email #{view.message.id} - {subject}\n"
        f"  {_classification_label(view.classifications)} - "
        f"Importance {action.importance}/5 - Confidence {round(action.confidence * 100)}%"
    )
    deadline = _deadline(action.deadline_at, action.deadline_date, timezone_name)
    if deadline:
        line += f"\n  {deadline}"
    elif action.deadline_text:
        line += f"\n  Stated deadline only: {_text(action.deadline_text, 160)}"
    line += f"\n  Evidence: {_text(action.evidence, 400)}"
    if view.associations:
        association = view.associations[0]
        line += (
            f"\n  Associated: {_label(association.module.value)} "
            f"{association.entity_type} #{association.entity_id}"
        )
    return line


def _classification_label(values: Sequence[EmailClassification]) -> str:
    if not values:
        return "Other"
    return ", ".join(_label(item.label.value) for item in values[:3])


def _classification_reason(values: Sequence[EmailClassification]) -> str:
    return values[0].reason if values else ""


def _deadline(
    deadline_at: datetime | None,
    deadline_date: date | None,
    timezone_name: str,
) -> str:
    if deadline_at is not None:
        local = deadline_at.astimezone(ZoneInfo(timezone_name))
        return "Due " + local.strftime("%a, %b %d at %I:%M %p").replace(" 0", " ")
    if deadline_date is not None:
        return "Due " + deadline_date.strftime("%a, %b %d, %Y")
    return ""


def _action_date(view: EmailActionView, timezone: ZoneInfo) -> date | None:
    if view.action.deadline_date is not None:
        return view.action.deadline_date
    if view.action.deadline_at is not None:
        return view.action.deadline_at.astimezone(timezone).date()
    return None


def _label(value: object) -> str:
    return _plain(str(value).replace("_", " ").title(), 100)


def _plain(value: object, limit: int) -> str:
    return " ".join(str(value).split()).strip()[:limit]


def _text(value: object, limit: int) -> str:
    return re.sub(r"([\\`*_~|\[\]<>])", r"\\\1", _plain(value, limit))


def _multiline(value: object, limit: int) -> str:
    raw = str(value).replace("\r\n", "\n").replace("\r", "\n")[:limit]
    return "\n".join(_text(line, limit) for line in raw.splitlines())


__all__ = [
    "render_email_actions",
    "render_email_authorization",
    "render_email_cleanup",
    "render_email_digest",
    "render_email_draft",
    "render_email_status",
    "render_email_sync",
]
