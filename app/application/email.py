from __future__ import annotations

import logging
import re
import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext, ActorSource, OwnerAuthorizationPolicy
from app.core.modules import MorningItem, MorningSection
from app.integrations.email import (
    EmailAuthenticator,
    EmailMessage,
    EmailProviderStatus,
    EmailReader,
)
from app.modules.email.actions import TraceableEmailActionExtractor, is_email_boilerplate_action
from app.modules.email.classifier import DeterministicEmailClassifier
from app.modules.email.config import EmailConfig
from app.modules.email.content import sanitize_retained_text
from app.modules.email.models import (
    ActionItemStatus,
    DraftStatus,
    EmailActionItem,
    EmailClassification,
    EmailEntityAssociation,
    LocalDraftSuggestion,
    StarredEmailSummary,
    StarredEmailSyncState,
    StoredEmailMessage,
)
from app.modules.email.repository import EmailRepository
from app.modules.email.starred import DeterministicStarredSummarizer, StarredSummarizer

from .email_associations import (
    EmailAssociationResolver,
    NullEmailAssociationResolver,
)
from .email_drafts import DeterministicDraftGenerator, DraftGenerator


LOGGER = logging.getLogger(__name__)
_EMAIL_MORNING_ACTOR = ActorContext(
    actor_id="email-morning",
    display_name="Email morning contributor",
    source=ActorSource.SYSTEM,
)


class EmailNotFoundError(LookupError):
    """Raised when retained local Email metadata cannot be found."""


@dataclass(frozen=True, slots=True)
class EmailSyncResult:
    provider: str
    lookback_days: int
    message_cap: int
    discovered: int
    created: int
    already_known: int
    processed: int
    actions_created: int
    associations_created: int
    association_failures: int
    pruned_for_limit: int
    synchronized_at: datetime


@dataclass(frozen=True, slots=True)
class EmailCleanupResult:
    expired_messages_removed: int
    excess_messages_removed: int

    @property
    def total_removed(self) -> int:
        return self.expired_messages_removed + self.excess_messages_removed


@dataclass(frozen=True, slots=True)
class EmailServiceStatus:
    provider_status: EmailProviderStatus
    retention_days: int
    retain_full_body: bool
    last_successful_sync_at: datetime | None


@dataclass(frozen=True, slots=True)
class EmailMessageView:
    message: StoredEmailMessage
    classifications: tuple[EmailClassification, ...]
    actions: tuple[EmailActionItem, ...]
    associations: tuple[EmailEntityAssociation, ...]

    @property
    def importance(self) -> int:
        values = [item.importance for item in self.classifications]
        values.extend(item.importance for item in self.actions)
        return max(values, default=1)

    @property
    def actionable(self) -> bool:
        return any(item.status is ActionItemStatus.PENDING for item in self.actions)


@dataclass(frozen=True, slots=True)
class EmailDigest:
    generated_at: datetime
    timezone_name: str
    actionable: tuple[EmailMessageView, ...]
    informational: tuple[EmailMessageView, ...]


@dataclass(frozen=True, slots=True)
class EmailActionView:
    action: EmailActionItem
    message: StoredEmailMessage
    classifications: tuple[EmailClassification, ...]
    associations: tuple[EmailEntityAssociation, ...]


@dataclass(frozen=True, slots=True)
class StarredEmailView:
    items: tuple[StarredEmailSummary, ...]
    state: StarredEmailSyncState | None
    generated_at: datetime

    @property
    def stale(self) -> bool:
        return self.state is not None and self.state.last_error_code is not None


@dataclass(frozen=True, slots=True)
class StarredEmailSyncResult:
    discovered: int
    removed_missing: bool
    synchronized_at: datetime


class EmailApplicationService:
    """Owner-authorized local analysis around an explicit read-only provider."""

    def __init__(
        self,
        reader: EmailReader,
        authenticator: EmailAuthenticator,
        repository: EmailRepository,
        config: EmailConfig,
        authorization: OwnerAuthorizationPolicy,
        timezone_name: str,
        *,
        association_resolver: EmailAssociationResolver | None = None,
        draft_generator: DraftGenerator | None = None,
        classifier: DeterministicEmailClassifier | None = None,
        action_extractor: TraceableEmailActionExtractor | None = None,
        starred_summarizer: StarredSummarizer | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.reader = reader
        self.authenticator = authenticator
        self.repository = repository
        self.config = config
        self.authorization = authorization
        self.timezone_name = timezone_name
        self.timezone = ZoneInfo(timezone_name)
        self.association_resolver = association_resolver or NullEmailAssociationResolver()
        self.draft_generator = draft_generator or DeterministicDraftGenerator()
        self.clock = clock or (lambda: datetime.now(UTC))
        self.classifier = classifier or DeterministicEmailClassifier(
            config, clock=self.clock
        )
        self.action_extractor = action_extractor or TraceableEmailActionExtractor(
            config,
            timezone_name=timezone_name,
            clock=self.clock,
        )
        self.starred_summarizer = starred_summarizer or DeterministicStarredSummarizer()

    @property
    def provider(self) -> str:
        raw = getattr(self.authenticator, "provider", "email")
        return _key(str(raw))

    def current_time(self) -> datetime:
        return self._now().astimezone(self.timezone)

    def status(self, actor: ActorContext) -> EmailServiceStatus:
        self.authorization.require_read(actor)
        provider_status = self.authenticator.status()
        sync_state = self.repository.get_sync_state(provider_status.provider)
        return EmailServiceStatus(
            provider_status=provider_status,
            retention_days=self.config.retention_days,
            retain_full_body=self.config.retention.retain_full_body,
            last_successful_sync_at=(
                None if sync_state is None else sync_state.last_successful_sync_at
            ),
        )

    def authorize(self, actor: ActorContext) -> EmailProviderStatus:
        self.authorization.require_mutation(actor)
        return self.authenticator.authorize()

    def sync(self, actor: ActorContext) -> EmailSyncResult:
        self.authorization.require_mutation(actor)
        now = self._now()
        cutoff = now - timedelta(days=self.config.sync.lookback_days)
        messages = tuple(
            sorted(
                (
                    message
                    for message in self.reader.list_messages(
                        days=self.config.sync.lookback_days,
                        limit=self.config.sync.max_messages_per_sync,
                    )
                    if message.received_at >= cutoff
                ),
                key=lambda message: (
                    message.received_at,
                    message.provider_message_id,
                ),
                reverse=True,
            )[: self.config.sync.max_messages_per_sync]
        )
        pending_thread_actions = self._pending_thread_action_semantics()
        created = 0
        already_known = 0
        processed = 0
        actions_created = 0
        associations_created = 0
        association_failures = 0

        for provider_message in messages:
            known = self.repository.get_message_by_provider_reference(
                provider_message.source,
                provider_message.provider_message_id,
            )
            if known is None:
                created += 1
            else:
                already_known += 1
            stored = self.repository.upsert_message(
                self._retained_message(provider_message, known=known, now=now)
            )

            try:
                candidates = self.association_resolver.resolve(provider_message)
            except Exception as exc:
                # Association enrichment is optional and must not discard safe email
                # processing. Never log message content or provider identifiers.
                LOGGER.warning(
                    "Email association enrichment failed safely: %s",
                    type(exc).__name__,
                )
                candidates = ()
                association_failures += 1

            classifications = self.classifier.classify(
                stored,
                body_text=provider_message.plain_text,
                association_hints=tuple(
                    (candidate.module, candidate.reason) for candidate in candidates
                ),
                classified_at=now,
            )
            self.repository.replace_classifications(stored.id, classifications)

            existing_associations = {
                (item.module.value, item.entity_type, item.entity_id): item
                for item in self.repository.list_associations(message_id=stored.id)
            }
            resolved_keys: set[tuple[str, str, int]] = set()
            for candidate in candidates:
                key = (candidate.module, candidate.entity_type, candidate.entity_id)
                resolved_keys.add(key)
                if key not in existing_associations:
                    associations_created += 1
                self.repository.upsert_association(
                    EmailEntityAssociation(
                        message_id=stored.id,
                        module=candidate.module,
                        entity_type=candidate.entity_type,
                        entity_id=candidate.entity_id,
                        reason=candidate.reason,
                        confidence=candidate.confidence,
                        created_at=now,
                        updated_at=now,
                    )
                )
            for key, association in existing_associations.items():
                if key not in resolved_keys and association.id is not None:
                    self.repository.delete_association(association.id)

            existing_action_keys = {
                item.extraction_key
                for item in self.repository.list_action_items(message_id=stored.id)
            }
            extracted = self.action_extractor.extract(
                stored,
                body_text=provider_message.plain_text,
                extracted_at=now,
            )
            thread_key = _thread_key(stored)
            for action in extracted:
                semantic = _action_semantic(action)
                prior_message_id = pending_thread_actions.get(thread_key, {}).get(semantic)
                if prior_message_id is not None and prior_message_id != stored.id:
                    continue
                if action.extraction_key not in existing_action_keys:
                    actions_created += 1
                self.repository.upsert_action_item(action)
                pending_thread_actions.setdefault(thread_key, {})[semantic] = stored.id

            if self.repository.mark_message_processed(
                stored.id,
                processed_at=now,
                retention_days=self.config.retention_days,
                updated_at=now,
            ) is None:
                raise EmailNotFoundError("Retained email disappeared during processing")
            processed += 1

        pruned = self.repository.enforce_message_limit(
            max_messages=self.config.max_messages,
            limit=self.config.cleanup_batch_size,
        )
        self.repository.record_successful_sync(
            self.provider,
            synced_at=now,
            updated_at=now,
        )
        return EmailSyncResult(
            provider=self.provider,
            lookback_days=self.config.sync.lookback_days,
            message_cap=self.config.sync.max_messages_per_sync,
            discovered=len(messages),
            created=created,
            already_known=already_known,
            processed=processed,
            actions_created=actions_created,
            associations_created=associations_created,
            association_failures=association_failures,
            pruned_for_limit=pruned,
            synchronized_at=now,
        )

    def sync_starred(self, actor: ActorContext) -> StarredEmailSyncResult:
        self.authorization.require_mutation(actor)
        now = self._now()
        cap = self.config.starred.max_messages
        messages = self.reader.list_starred_messages(limit=cap)
        summaries: list[StarredEmailSummary] = []
        for message in messages:
            digest = hashlib.sha256("\n".join((
                "starred-summary-v2",
                message.subject,
                message.snippet,
                message.plain_text,
                message.sender.address if message.sender else "",
            )).encode("utf-8")).hexdigest()
            known = self.repository.get_starred_summary(
                message.source, message.provider_message_id
            )
            if known is not None and known.content_hash == digest:
                summaries.append(replace(
                    known,
                    thread_reference=message.provider_thread_id,
                    received_at=message.received_at,
                    updated_at=now,
                ))
                continue
            content = self.starred_summarizer.summarize(message)
            summaries.append(StarredEmailSummary(
                provider=message.source,
                provider_message_id=message.provider_message_id,
                thread_reference=message.provider_thread_id,
                sender_name=message.sender.name if message.sender and message.sender.name else None,
                sender_address=message.sender.address if message.sender else None,
                subject=sanitize_retained_text(message.subject, limit=500),
                received_at=message.received_at,
                content_hash=digest,
                summary=content.summary,
                action=None,
                deadline_date=content.deadline_date,
                deadline_text=content.deadline_text,
                created_at=now if known is None else known.created_at,
                updated_at=now,
            ))
        complete = len(messages) < cap
        self.repository.replace_starred_snapshot(
            self.provider, summaries, synced_at=now, complete=complete
        )
        return StarredEmailSyncResult(len(messages), complete, now)

    def record_starred_failure(self, error_code: str) -> None:
        self.repository.record_starred_failure(
            self.provider, attempted_at=self._now(), error_code=error_code
        )

    def starred(self, actor: ActorContext) -> StarredEmailView:
        self.authorization.require_read(actor)
        today = self.current_time().date()
        items = tuple(sorted(
            self.repository.list_starred_summaries(limit=self.config.starred.max_messages),
            key=lambda item: (
                0 if item.deadline_date is not None and item.deadline_date < today else 1,
                item.deadline_date or date.max,
                -item.received_at.timestamp(),
            ),
        ))
        return StarredEmailView(
            items=items,
            state=self.repository.get_starred_sync_state(self.provider),
            generated_at=self.current_time(),
        )

    def digest(self, actor: ActorContext, *, limit: int = 10) -> EmailDigest:
        self.authorization.require_read(actor)
        limit = _limit(limit, maximum=25)
        views = tuple(
            self._message_view(item)
            for item in self.repository.list_messages(limit=100)
        )
        actionable = tuple(
            sorted(
                (view for view in views if view.actionable),
                key=lambda view: self._message_view_key(view, actionable=True),
            )[:limit]
        )
        informational = tuple(
            sorted(
                (view for view in views if not view.actionable),
                key=lambda view: self._message_view_key(view, actionable=False),
            )[:limit]
        )
        return EmailDigest(
            generated_at=self.current_time(),
            timezone_name=self.timezone_name,
            actionable=actionable,
            informational=informational,
        )

    def action_views(
        self, actor: ActorContext, *, limit: int = 50
    ) -> tuple[EmailActionView, ...]:
        self.authorization.require_read(actor)
        limit = _limit(limit, maximum=500)
        values: list[EmailActionView] = []
        for action in self.repository.list_action_items(
            statuses=(ActionItemStatus.PENDING,), limit=500
        ):
            if is_email_boilerplate_action(action.title):
                continue
            message = self.repository.get_message(action.message_id)
            if message is None:
                continue
            values.append(
                EmailActionView(
                    action=action,
                    message=message,
                    classifications=tuple(
                        self.repository.list_classifications(message_id=message.id)
                    ),
                    associations=tuple(
                        self.repository.list_associations(message_id=message.id)
                    ),
                )
            )
        return tuple(sorted(values, key=self._action_view_key)[:limit])

    def cleanup(self, actor: ActorContext) -> EmailCleanupResult:
        self.authorization.require_mutation(actor)
        expired = self.repository.cleanup_expired_messages(
            now=self._now(), limit=self.config.cleanup_batch_size
        )
        excess = self.repository.enforce_message_limit(
            max_messages=self.config.max_messages,
            limit=self.config.cleanup_batch_size,
        )
        return EmailCleanupResult(expired, excess)

    def create_draft_suggestion(
        self, actor: ActorContext, source_message_id: int
    ) -> LocalDraftSuggestion:
        self.authorization.require_mutation(actor)
        message = self._message(source_message_id)
        classifications = tuple(
            self.repository.list_classifications(message_id=message.id)
        )
        actions = tuple(self.repository.list_action_items(message_id=message.id))
        content = self.draft_generator.generate(
            message,
            classifications=classifications,
            actions=actions,
        )
        now = self._now()
        return self.repository.upsert_draft_suggestion(
            LocalDraftSuggestion(
                source_message_id=message.id,
                suggestion_key="deterministic_reply_v1",
                intended_recipient=content.intended_recipient,
                subject=content.subject,
                body_text=content.body_text[: self.config.draft_max_chars],
                thread_reference=message.thread_reference,
                rationale=content.rationale,
                status=DraftStatus.SUGGESTED,
                created_at=now,
                updated_at=now,
            )
        )

    def get_draft_suggestion(
        self, actor: ActorContext, draft_id: int
    ) -> LocalDraftSuggestion:
        self.authorization.require_read(actor)
        draft = self.repository.get_draft_suggestion(_positive_id(draft_id))
        if draft is None:
            raise EmailNotFoundError(f"Local email draft {draft_id} was not found")
        return draft

    def draft_suggestions(
        self, actor: ActorContext, *, limit: int = 50
    ) -> tuple[LocalDraftSuggestion, ...]:
        """Return bounded local suggestions without exposing Gmail write behavior."""

        self.authorization.require_read(actor)
        limit = _limit(limit, maximum=200)
        return tuple(self.repository.list_draft_suggestions(limit=limit))

    def edit_draft_suggestion(
        self,
        actor: ActorContext,
        draft_id: int,
        *,
        subject: str | None = None,
        body_text: str | None = None,
    ) -> LocalDraftSuggestion:
        self.authorization.require_mutation(actor)
        if subject is None and body_text is None:
            raise ValueError("a draft subject or body update is required")
        draft = self.get_draft_suggestion(actor, draft_id)
        updated = replace(
            draft,
            subject=draft.subject if subject is None else subject,
            body_text=draft.body_text if body_text is None else body_text,
            status=DraftStatus.EDITED,
            finalized_at=None,
            updated_at=self._now(),
        )
        persisted = self.repository.update_draft_suggestion(updated)
        if persisted is None:
            raise EmailNotFoundError(f"Local email draft {draft_id} was not found")
        return persisted

    def discard_draft_suggestion(
        self, actor: ActorContext, draft_id: int
    ) -> LocalDraftSuggestion:
        self.authorization.require_mutation(actor)
        draft = self.get_draft_suggestion(actor, draft_id)
        now = self._now()
        persisted = self.repository.update_draft_suggestion(
            replace(
                draft,
                status=DraftStatus.DISCARDED,
                finalized_at=now,
                updated_at=now,
            )
        )
        if persisted is None:
            raise EmailNotFoundError(f"Local email draft {draft_id} was not found")
        return persisted

    def _retained_message(
        self,
        message: EmailMessage,
        *,
        known: StoredEmailMessage | None,
        now: datetime,
    ) -> StoredEmailMessage:
        sender = message.sender
        return StoredEmailMessage(
            provider=message.source,
            provider_message_id=message.provider_message_id,
            thread_reference=message.provider_thread_id,
            sender_name=(
                sanitize_retained_text(sender.name, limit=320)
                if sender is not None and sender.name
                else None
            ),
            sender_address=sender.address if sender is not None else None,
            subject=sanitize_retained_text(message.subject, limit=500),
            snippet=sanitize_retained_text(
                message.snippet,
                limit=self.config.snippet_max_chars,
            ),
            received_at=message.received_at,
            is_unread="unread" in message.labels,
            has_attachments=bool(message.attachments),
            attachment_count=len(message.attachments),
            processed_at=None if known is None else known.processed_at,
            expires_at=None if known is None else known.expires_at,
            created_at=now if known is None else known.created_at,
            updated_at=now,
        )

    def _message_view(self, message: StoredEmailMessage) -> EmailMessageView:
        return EmailMessageView(
            message=message,
            classifications=tuple(
                self.repository.list_classifications(message_id=message.id)
            ),
            actions=tuple(
                action for action in self.repository.list_action_items(
                    message_id=message.id,
                    statuses=(ActionItemStatus.PENDING,),
                )
                if not is_email_boilerplate_action(action.title)
            ),
            associations=tuple(
                self.repository.list_associations(message_id=message.id)
            ),
        )

    def _message(self, message_id: int) -> StoredEmailMessage:
        value = self.repository.get_message(_positive_id(message_id))
        if value is None:
            raise EmailNotFoundError(f"Retained email {message_id} was not found")
        return value

    def _pending_thread_action_semantics(self) -> dict[str, dict[str, int]]:
        values: dict[str, dict[str, int]] = {}
        for action in self.repository.list_action_items(
            statuses=(ActionItemStatus.PENDING,), limit=500
        ):
            message = self.repository.get_message(action.message_id)
            if message is None:
                continue
            values.setdefault(_thread_key(message), {})[
                _action_semantic(action)
            ] = message.id
        return values

    def _action_view_key(self, view: EmailActionView) -> tuple[object, ...]:
        local_today = self.current_time().date()
        action = view.action
        due_date = _action_date(action, self.timezone)
        if due_date is None:
            group = 3
            resolved_date = date.max
        elif due_date < local_today:
            group = 0
            resolved_date = due_date
        elif due_date == local_today:
            group = 1
            resolved_date = due_date
        else:
            group = 2
            resolved_date = due_date
        return (
            group,
            resolved_date,
            -action.importance,
            -action.confidence,
            action.id or 0,
        )

    def _message_view_key(
        self, view: EmailMessageView, *, actionable: bool
    ) -> tuple[object, ...]:
        if actionable:
            pending = tuple(
                item for item in view.actions if item.status is ActionItemStatus.PENDING
            )
            due = min(
                (_action_date(item, self.timezone) for item in pending),
                key=lambda value: (value is None, value or date.max),
                default=None,
            )
            due_key = due or date.max
        else:
            due_key = date.max
        return (
            due_key,
            -view.importance,
            -view.message.received_at.timestamp(),
            view.message.id or 0,
        )

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Email clock must return a timezone-aware datetime")
        return value.astimezone(UTC)


class EmailMorningContributor:
    """Add only bounded open Email actions between Calendar and News."""

    name = "email"
    title = "Email"
    priority = 8

    def __init__(
        self, service: EmailApplicationService, *, max_items: int | None = None
    ) -> None:
        resolved = service.config.morning_max_items if max_items is None else max_items
        self.max_items = _limit(resolved, maximum=10)
        self.service = service

    def build_morning_section(self) -> MorningSection | None:
        views = self.service.action_views(
            _EMAIL_MORNING_ACTOR, limit=self.max_items
        )
        if not views:
            return None
        items = tuple(
            MorningItem(
                title=view.action.title,
                detail=_morning_detail(
                    view.action,
                    view.classifications,
                    self.service.timezone,
                ),
            )
            for view in views[: self.max_items]
        )
        return MorningSection(
            module=self.name,
            title=self.title,
            items=items,
            priority=self.priority,
        )


def _morning_detail(
    action: EmailActionItem,
    classifications: Sequence[EmailClassification],
    timezone: ZoneInfo,
) -> str:
    label = (
        classifications[0].label.value.replace("_", " ").title()
        if classifications
        else "Email"
    )
    details = [label, f"Importance {action.importance}/5"]
    due = _action_date(action, timezone)
    if due is not None:
        details.append(f"Due {due.isoformat()}")
    elif action.deadline_text:
        details.append(f"Stated deadline: {action.deadline_text}")
    return " - ".join(details)


def _thread_key(message: StoredEmailMessage) -> str:
    reference = message.thread_reference or message.provider_message_id
    return f"{message.provider}:{reference}"


def _action_semantic(action: EmailActionItem) -> str:
    title = re.sub(r"[^a-z0-9]+", " ", action.title.casefold()).strip()
    return f"{action.category.value}:{title}"


def _action_date(action: EmailActionItem, timezone: ZoneInfo) -> date | None:
    if action.deadline_date is not None:
        return action.deadline_date
    if action.deadline_at is not None:
        return action.deadline_at.astimezone(timezone).date()
    return None


def _key(value: str) -> str:
    normalized = "_".join(value.casefold().replace("-", " ").split())
    return normalized or "email"


def _positive_id(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("email reference must be a positive integer")
    return value


def _limit(value: object, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"limit must be from 1 to {maximum}")
    return value


__all__ = [
    "EmailActionView",
    "EmailApplicationService",
    "EmailCleanupResult",
    "EmailDigest",
    "EmailMessageView",
    "EmailMorningContributor",
    "EmailNotFoundError",
    "EmailServiceStatus",
    "EmailSyncResult",
    "StarredEmailSyncResult",
    "StarredEmailView",
]
