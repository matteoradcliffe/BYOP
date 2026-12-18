"""Offline-first Email Assistant domain and persistence boundary."""

from .actions import TraceableEmailActionExtractor
from .classifier import DeterministicEmailClassifier
from .config import (
    EmailClassificationRule,
    EmailConfig,
    EmailImportanceConfig,
    EmailMorningConfig,
    EmailRetentionConfig,
    EmailSyncConfig,
    load_email_config,
)
from .content import sanitize_retained_text
from .migrations import EMAIL_ASSISTANT_CORE_MIGRATION, EMAIL_MIGRATIONS
from .models import (
    ActionItemStatus,
    AssociationModule,
    DraftStatus,
    EmailActionCategory,
    EmailActionItem,
    EmailClassification,
    EmailEntityAssociation,
    EmailLabel,
    EmailSourceField,
    EmailSyncState,
    LocalDraftSuggestion,
    StoredEmailMessage,
)
from .repository import EmailRepository

__all__ = [
    "ActionItemStatus",
    "AssociationModule",
    "DraftStatus",
    "EmailActionCategory",
    "EmailActionItem",
    "EmailClassification",
    "EmailClassificationRule",
    "EmailConfig",
    "EmailEntityAssociation",
    "EmailImportanceConfig",
    "EmailLabel",
    "EmailMorningConfig",
    "EmailRepository",
    "EmailRetentionConfig",
    "EmailSourceField",
    "EmailSyncConfig",
    "EmailSyncState",
    "EMAIL_ASSISTANT_CORE_MIGRATION",
    "EMAIL_MIGRATIONS",
    "LocalDraftSuggestion",
    "StoredEmailMessage",
    "DeterministicEmailClassifier",
    "TraceableEmailActionExtractor",
    "load_email_config",
    "sanitize_retained_text",
]
