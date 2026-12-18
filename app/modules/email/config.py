from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT, load_yaml

from .models import EmailLabel, MAX_DRAFT_CHARS, MAX_SNIPPET_CHARS


@dataclass(frozen=True, slots=True)
class EmailSyncConfig:
    lookback_days: int = 7
    max_messages_per_sync: int = 100

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "lookback_days",
            _bounded_int(self.lookback_days, "sync.lookback_days", 1, 30),
        )
        object.__setattr__(
            self,
            "max_messages_per_sync",
            _bounded_int(
                self.max_messages_per_sync,
                "sync.max_messages_per_sync",
                1,
                100,
            ),
        )


@dataclass(frozen=True, slots=True)
class EmailRetentionConfig:
    processed_message_days: int = 30
    retain_full_body: bool = False
    max_messages: int = 5000
    cleanup_batch_size: int = 250

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "processed_message_days",
            _bounded_int(
                self.processed_message_days,
                "retention.processed_message_days",
                1,
                3650,
            ),
        )
        if self.retain_full_body is not False:
            raise ValueError("retention.retain_full_body must remain false")
        object.__setattr__(
            self,
            "max_messages",
            _bounded_int(
                self.max_messages,
                "retention.max_messages",
                1,
                100_000,
            ),
        )
        object.__setattr__(
            self,
            "cleanup_batch_size",
            _bounded_int(
                self.cleanup_batch_size,
                "retention.cleanup_batch_size",
                1,
                1000,
            ),
        )


@dataclass(frozen=True, slots=True)
class EmailImportanceConfig:
    action_threshold: int = 4

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "action_threshold",
            _bounded_int(
                self.action_threshold,
                "importance.action_threshold",
                1,
                5,
            ),
        )


@dataclass(frozen=True, slots=True)
class EmailMorningConfig:
    max_items: int = 3

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "max_items",
            _bounded_int(self.max_items, "morning.max_items", 1, 20),
        )


@dataclass(frozen=True, slots=True)
class EmailStarredConfig:
    enabled: bool = True
    poll_interval_seconds: int = 300
    max_messages: int = 100

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError("starred.enabled must be true or false")
        object.__setattr__(self, "poll_interval_seconds", _bounded_int(
            self.poll_interval_seconds, "starred.poll_interval_seconds", 60, 3600
        ))
        object.__setattr__(self, "max_messages", _bounded_int(
            self.max_messages, "starred.max_messages", 1, 100
        ))


@dataclass(frozen=True, slots=True)
class EmailClassificationRule:
    label: EmailLabel | str
    keywords: tuple[str, ...]
    sender_domains: tuple[str, ...] = ()
    importance: int = 3

    def __post_init__(self) -> None:
        label = _enum(EmailLabel, self.label)
        keywords = _normalized_terms(self.keywords, "classification keywords")
        domains = tuple(
            term.removeprefix("@").casefold()
            for term in _normalized_terms(
                self.sender_domains,
                "classification sender_domains",
            )
        )
        if not keywords and not domains:
            raise ValueError("classification rules require keywords or sender_domains")
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "keywords", keywords)
        object.__setattr__(self, "sender_domains", domains)
        object.__setattr__(
            self,
            "importance",
            _bounded_int(self.importance, "classification importance", 1, 5),
        )


@dataclass(frozen=True, slots=True)
class EmailConfig:
    sync: EmailSyncConfig
    retention: EmailRetentionConfig
    importance: EmailImportanceConfig
    morning: EmailMorningConfig
    starred: EmailStarredConfig
    snippet_max_chars: int
    draft_max_chars: int
    classifier_key: str
    default_classification_importance: int
    classification_rules: tuple[EmailClassificationRule, ...]
    action_markers: tuple[str, ...]
    imperative_action_markers: tuple[str, ...]
    urgent_action_keywords: tuple[str, ...]
    default_action_importance: int

    def __post_init__(self) -> None:
        for field_name, expected_type in (
            ("sync", EmailSyncConfig),
            ("retention", EmailRetentionConfig),
            ("importance", EmailImportanceConfig),
            ("morning", EmailMorningConfig),
            ("starred", EmailStarredConfig),
        ):
            if not isinstance(getattr(self, field_name), expected_type):
                raise ValueError(f"{field_name} must be {expected_type.__name__}")
        bounds = {
            "snippet_max_chars": (1, MAX_SNIPPET_CHARS),
            "draft_max_chars": (1, MAX_DRAFT_CHARS),
            "default_classification_importance": (1, 5),
            "default_action_importance": (1, 5),
        }
        for field_name, (minimum, maximum) in bounds.items():
            object.__setattr__(
                self,
                field_name,
                _bounded_int(getattr(self, field_name), field_name, minimum, maximum),
            )
        classifier_key = _required_text(self.classifier_key, "classifier_key")
        if len(classifier_key) > 100:
            raise ValueError("classifier_key cannot exceed 100 characters")
        object.__setattr__(self, "classifier_key", classifier_key)
        rules = tuple(self.classification_rules)
        if not all(isinstance(rule, EmailClassificationRule) for rule in rules):
            raise ValueError(
                "classification_rules must contain EmailClassificationRule values"
            )
        labels = [rule.label for rule in rules]
        if len(labels) != len(set(labels)):
            raise ValueError("classification rule labels cannot repeat")
        object.__setattr__(self, "classification_rules", rules)
        markers = _normalized_terms(self.action_markers, "action_markers")
        if not markers:
            raise ValueError("action_markers cannot be empty")
        object.__setattr__(self, "action_markers", markers)
        imperative_markers = _normalized_terms(
            self.imperative_action_markers,
            "imperative_action_markers",
        )
        if not imperative_markers:
            raise ValueError("imperative_action_markers cannot be empty")
        object.__setattr__(
            self,
            "imperative_action_markers",
            imperative_markers,
        )
        object.__setattr__(
            self,
            "urgent_action_keywords",
            _normalized_terms(
                self.urgent_action_keywords,
                "urgent_action_keywords",
            ),
        )

    @property
    def retention_days(self) -> int:
        return self.retention.processed_message_days

    @property
    def max_messages(self) -> int:
        return self.retention.max_messages

    @property
    def cleanup_batch_size(self) -> int:
        return self.retention.cleanup_batch_size

    @property
    def action_threshold(self) -> int:
        return self.importance.action_threshold

    @property
    def morning_max_items(self) -> int:
        return self.morning.max_items


def load_email_config(path: Path | None = None) -> EmailConfig:
    raw = load_yaml(path or PROJECT_ROOT / "config" / "email.yaml")
    email = _mapping(raw.get("email"), "email")
    sync = _mapping(email.get("sync", {}), "email.sync")
    retention = _mapping(email.get("retention", {}), "email.retention")
    importance = _mapping(email.get("importance", {}), "email.importance")
    morning = _mapping(email.get("morning", {}), "email.morning")
    starred = _mapping(email.get("starred", {}), "email.starred")
    classifier = _mapping(email.get("classifier"), "email.classifier")
    actions = _mapping(email.get("actions"), "email.actions")
    raw_rules = classifier.get("rules")
    if not isinstance(raw_rules, list):
        raise ValueError("email.classifier.rules must be a list")
    return EmailConfig(
        sync=EmailSyncConfig(
            lookback_days=sync.get("lookback_days", 7),
            max_messages_per_sync=sync.get("max_messages_per_sync", 100),
        ),
        retention=EmailRetentionConfig(
            processed_message_days=retention.get("processed_message_days", 30),
            retain_full_body=retention.get("retain_full_body", False),
            max_messages=retention.get("max_messages", 5000),
            cleanup_batch_size=retention.get("cleanup_batch_size", 250),
        ),
        importance=EmailImportanceConfig(
            action_threshold=importance.get("action_threshold", 4),
        ),
        morning=EmailMorningConfig(max_items=morning.get("max_items", 3)),
        starred=EmailStarredConfig(
            enabled=starred.get("enabled", True),
            poll_interval_seconds=starred.get("poll_interval_seconds", 300),
            max_messages=starred.get("max_messages", 100),
        ),
        snippet_max_chars=email.get("snippet_max_chars", MAX_SNIPPET_CHARS),
        draft_max_chars=email.get("draft_max_chars", MAX_DRAFT_CHARS),
        classifier_key=classifier.get("key"),
        default_classification_importance=classifier.get("default_importance"),
        classification_rules=tuple(_parse_rule(value) for value in raw_rules),
        action_markers=_string_tuple(actions.get("markers"), "email.actions.markers"),
        imperative_action_markers=_string_tuple(
            actions.get(
                "imperative_markers",
                [
                    "reply",
                    "respond",
                    "submit",
                    "review",
                    "confirm",
                    "complete",
                    "schedule",
                ],
            ),
            "email.actions.imperative_markers",
        ),
        urgent_action_keywords=_string_tuple(
            actions.get("urgent_keywords", []),
            "email.actions.urgent_keywords",
        ),
        default_action_importance=actions.get("default_importance"),
    )


def _parse_rule(value: Any) -> EmailClassificationRule:
    if not isinstance(value, dict):
        raise ValueError("email.classifier.rules entries must be mappings")
    return EmailClassificationRule(
        label=value.get("label"),
        keywords=_string_tuple(value.get("keywords", []), "rule keywords"),
        sender_domains=_string_tuple(
            value.get("sender_domains", []),
            "rule sender_domains",
        ),
        importance=value.get("importance", 3),
    )


def _mapping(value: object, field_name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be a mapping")
    return value


def _string_tuple(value: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be a list")
    if not all(isinstance(item, str) for item in value):
        raise ValueError(f"{field_name} entries must be strings")
    return tuple(value)


def _normalized_terms(values: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{field_name} must be a tuple")
    normalized: list[str] = []
    for value in values:
        term = _required_text(value, field_name).casefold()
        if len(term) > 100:
            raise ValueError(f"{field_name} entries cannot exceed 100 characters")
        if term not in normalized:
            normalized.append(term)
    return tuple(normalized)


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    normalized = " ".join(value.split()).strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty")
    return normalized


def _bounded_int(value: object, field_name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{field_name} must be from {minimum} to {maximum}")
    return value


def _enum(enum_type: type[EmailLabel], value: EmailLabel | str) -> EmailLabel:
    if isinstance(value, enum_type):
        return value
    normalized = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
    try:
        return enum_type(normalized)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_type)
        raise ValueError(f"Expected one of: {allowed}") from exc


__all__ = [
    "EmailClassificationRule",
    "EmailConfig",
    "EmailImportanceConfig",
    "EmailMorningConfig",
    "EmailRetentionConfig",
    "EmailSyncConfig",
    "EmailStarredConfig",
    "load_email_config",
]
