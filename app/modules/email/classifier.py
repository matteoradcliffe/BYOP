from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
import re

from .config import EmailClassificationRule, EmailConfig
from .models import (
    AssociationModule,
    EmailClassification,
    EmailLabel,
    MAX_REASON_CHARS,
    StoredEmailMessage,
)


_NEGATED_ACTION = re.compile(
    r"\b(?:no\s+(?:action|reply|response)\s+(?:is\s+)?"
    r"(?:needed|required|necessary)|(?:do\s+not|don't)\s+"
    r"(?:reply|respond|submit|review|confirm|complete|schedule))\b",
    re.IGNORECASE,
)


class DeterministicEmailClassifier:
    """Configurable, explainable multi-label classification with no network calls."""

    def __init__(
        self,
        config: EmailConfig,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(config, EmailConfig):
            raise ValueError("config must be an EmailConfig")
        self.config = config
        self._clock = clock or (lambda: datetime.now(UTC))

    def classify(
        self,
        message: StoredEmailMessage,
        *,
        body_text: str | None = None,
        association_hints: Iterable[
            tuple[AssociationModule | str, str]
        ] = (),
        classified_at: datetime | None = None,
    ) -> tuple[EmailClassification, ...]:
        """Classify bounded metadata and an optional transient body.

        `body_text` is inspected in memory only. Classification records contain the
        configured matching term and source name, never body excerpts.
        """

        if not isinstance(message, StoredEmailMessage):
            raise ValueError("message must be a StoredEmailMessage")
        if message.id is None:
            raise ValueError("message must be persisted before classification")
        if body_text is not None and not isinstance(body_text, str):
            raise ValueError("body_text must be text or None")

        when = _as_utc(classified_at or self._clock(), "classified_at")
        searchable = {
            "subject": _searchable(message.subject),
            "snippet": _searchable(message.snippet),
        }
        if body_text:
            searchable["body"] = _searchable(body_text)
        sender_domain = _sender_domain(message.sender_address)

        signal_importance, signal_reasons = _importance_signals(
            searchable,
            action_markers=self.config.action_markers,
            imperative_markers=self.config.imperative_action_markers,
            urgent_keywords=self.config.urgent_action_keywords,
            action_threshold=self.config.action_threshold,
        )
        matches: dict[EmailLabel, tuple[int, list[str]]] = {}
        for rule in self.config.classification_rules:
            evidence = _match_rule(rule, searchable, sender_domain)
            if not evidence:
                continue
            importance = max(rule.importance, signal_importance)
            matches[rule.label] = (
                importance,
                [*evidence, *signal_reasons],
            )

        for raw_module, raw_reason in association_hints:
            module = _association_module(raw_module)
            reason = _association_reason(raw_reason)
            label = EmailLabel(module.value)
            association_evidence = f"Resolved {module.value} association: {reason}"
            if label in matches:
                importance, evidence = matches[label]
                matches[label] = (importance, [*evidence, association_evidence])
            else:
                matches[label] = (
                    max(self.config.action_threshold, signal_importance),
                    [association_evidence, *signal_reasons],
                )

        if not matches:
            matches[EmailLabel.OTHER] = (
                max(self.config.default_classification_importance, signal_importance),
                [
                    "No configured keyword, sender-domain, or association "
                    "rule matched.",
                    *signal_reasons,
                ],
            )

        results = [
            EmailClassification(
                message_id=message.id,
                label=label,
                importance=importance,
                reason=_bounded_reason(evidence),
                classifier_key=self.config.classifier_key,
                classified_at=when,
                created_at=when,
                updated_at=when,
            )
            for label, (importance, evidence) in matches.items()
        ]
        return tuple(
            sorted(results, key=lambda item: (-item.importance, item.label.value))
        )


def _match_rule(
    rule: EmailClassificationRule,
    searchable: dict[str, str],
    sender_domain: str | None,
) -> list[str]:
    evidence: list[str] = []
    for source_name, text in searchable.items():
        matches = [keyword for keyword in rule.keywords if _contains(text, keyword)]
        if matches:
            quoted = ", ".join(f'"{value}"' for value in matches)
            evidence.append(f"Matched {source_name} keyword(s): {quoted}")
    domain_matches = [
        domain
        for domain in rule.sender_domains
        if sender_domain is not None
        and (sender_domain == domain or sender_domain.endswith(f".{domain}"))
    ]
    if domain_matches:
        evidence.append(
            "Matched sender domain rule(s): "
            + ", ".join(f'"{value}"' for value in domain_matches)
        )
    return evidence


def _contains(text: str, term: str) -> bool:
    escaped = re.escape(_searchable(term)).replace(r"\ ", r"\s+")
    return re.search(rf"(?<!\w){escaped}(?!\w)", text) is not None


def _searchable(value: str) -> str:
    return " ".join(value.casefold().split())


def _sender_domain(address: str | None) -> str | None:
    if address is None or "@" not in address:
        return None
    domain = address.rsplit("@", 1)[1].strip().rstrip(".").casefold()
    return domain or None


def _importance_signals(
    searchable: dict[str, str],
    *,
    action_markers: tuple[str, ...],
    imperative_markers: tuple[str, ...],
    urgent_keywords: tuple[str, ...],
    action_threshold: int,
) -> tuple[int, list[str]]:
    text = " ".join(searchable.values())
    importance = 1
    reasons: list[str] = []
    has_action_request = False
    for source_text in searchable.values():
        if _NEGATED_ACTION.search(source_text) is not None:
            continue
        if any(_contains(source_text, value) for value in action_markers):
            has_action_request = True
            break
        if any(_starts_with(source_text, value) for value in imperative_markers):
            has_action_request = True
            break
    if has_action_request:
        importance = max(importance, action_threshold)
        reasons.append("Importance raised by an explicit reply/action request.")
    if re.search(
        r"\b(?:due|deadline|by|before)\s+(?:today|tomorrow|\d{4}-\d{2}-\d{2}|"
        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)",
        text,
    ):
        importance = max(importance, action_threshold)
        reasons.append("Importance raised by explicit deadline language.")
    if any(_contains(text, value) for value in urgent_keywords):
        importance = 5
        reasons.append("Importance raised by a configured urgent signal.")
    security_terms = (
        "security alert",
        "password reset",
        "suspicious sign-in",
        "new sign-in",
        "verification code",
        "account locked",
    )
    if any(_contains(text, value) for value in security_terms):
        importance = 5
        reasons.append("Importance raised by an explicit account-security signal.")
    return importance, reasons


def _association_module(value: AssociationModule | str) -> AssociationModule:
    if isinstance(value, AssociationModule):
        return value
    normalized = str(value).strip().casefold()
    try:
        return AssociationModule(normalized)
    except ValueError:
        raise ValueError(f"Invalid association module: {value!r}") from None


def _association_reason(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("association hint reasons must be text")
    normalized = " ".join(value.split()).strip()
    if not normalized:
        raise ValueError("association hint reasons cannot be empty")
    return normalized[:500]


def _bounded_reason(parts: list[str]) -> str:
    reason = "; ".join(dict.fromkeys(parts))
    if len(reason) <= MAX_REASON_CHARS:
        return reason
    return reason[: MAX_REASON_CHARS - 3].rstrip() + "..."


def _starts_with(text: str, term: str) -> bool:
    escaped = re.escape(_searchable(term)).replace(r"\ ", r"\s+")
    return re.search(rf"^\s*{escaped}(?!\w)", text) is not None


def _as_utc(value: datetime, field_name: str) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


__all__ = ["DeterministicEmailClassifier"]
