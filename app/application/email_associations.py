from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from app.core.actors import ActorContext, ActorSource
from app.integrations.email import EmailMessage
from app.modules.career.service import CareerApplicationService
from app.modules.school.service import SchoolApplicationService
from app.modules.shpe.service import SHPEApplicationService


_EMAIL_ACTOR = ActorContext(
    actor_id="email-association",
    display_name="Email association service",
    source=ActorSource.SYSTEM,
)


@dataclass(frozen=True, slots=True)
class EmailAssociationCandidate:
    """Provider-neutral suggestion; creating one never mutates another module."""

    module: str
    entity_type: str
    entity_id: int
    confidence: float
    reason: str

    def __post_init__(self) -> None:
        module = _key(self.module)
        entity_type = _key(self.entity_type)
        if module not in {"career", "school", "shpe"}:
            raise ValueError("email association module is unsupported")
        if isinstance(self.entity_id, bool) or self.entity_id < 1:
            raise ValueError("email association entity_id must be positive")
        confidence = float(self.confidence)
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("email association confidence must be from 0 to 1")
        reason = " ".join(self.reason.split()).strip()
        if not reason:
            raise ValueError("email association reason cannot be empty")
        object.__setattr__(self, "module", module)
        object.__setattr__(self, "entity_type", entity_type)
        object.__setattr__(self, "confidence", round(confidence, 3))
        object.__setattr__(self, "reason", reason[:500])


class EmailAssociationResolver(Protocol):
    def resolve(
        self, message: EmailMessage
    ) -> tuple[EmailAssociationCandidate, ...]: ...


class PersonalOpsEmailAssociationResolver:
    """Conservatively match email text against public module service boundaries."""

    def __init__(
        self,
        *,
        career_service: CareerApplicationService | None = None,
        school_service: SchoolApplicationService | None = None,
        shpe_service: SHPEApplicationService | None = None,
        minimum_confidence: float = 0.84,
    ) -> None:
        if not 0.5 <= minimum_confidence <= 1.0:
            raise ValueError("minimum_confidence must be from 0.5 to 1")
        self.career_service = career_service
        self.school_service = school_service
        self.shpe_service = shpe_service
        self.minimum_confidence = minimum_confidence

    def resolve(
        self, message: EmailMessage
    ) -> tuple[EmailAssociationCandidate, ...]:
        text = _message_text(message)
        sender_address = message.sender.address if message.sender is not None else ""
        candidates: list[EmailAssociationCandidate] = []
        if self.career_service is not None:
            candidates.extend(self._career(text, sender_address))
        if self.school_service is not None:
            candidates.extend(self._school(text, sender_address))
        if self.shpe_service is not None:
            candidates.extend(self._shpe(text, sender_address))
        return _deduplicated(candidates, self.minimum_confidence)

    def _career(
        self, text: str, sender_address: str
    ) -> tuple[EmailAssociationCandidate, ...]:
        service = self.career_service
        if service is None:
            return ()
        candidates: list[EmailAssociationCandidate] = []
        sender_companies: set[str] = set()
        for contact in service.list_contacts(_EMAIL_ACTOR, limit=200):
            if contact.id is None:
                continue
            if contact.email and contact.email.casefold() == sender_address:
                candidates.append(
                    EmailAssociationCandidate(
                        "career",
                        "contact",
                        contact.id,
                        1.0,
                        "Sender address exactly matched a known Career contact.",
                    )
                )
                if contact.company:
                    sender_companies.add(_phrase(contact.company))

        opportunities = service.list_opportunities(_EMAIL_ACTOR, limit=200)
        opportunity_by_id = {item.id: item for item in opportunities if item.id is not None}
        for opportunity in opportunities:
            if opportunity.id is None:
                continue
            if _phrase(opportunity.company) in sender_companies:
                matched, reason = (
                    0.98,
                    "Exact sender contact and stored company matched this opportunity.",
                )
            else:
                matched, reason = _named_entity_match(
                    text,
                    primary=opportunity.company,
                    secondary=opportunity.role_title,
                )
            if matched:
                candidates.append(
                    EmailAssociationCandidate(
                        "career", "opportunity", opportunity.id, matched, reason
                    )
                )

        for application in service.list_active_applications(_EMAIL_ACTOR, limit=200):
            if application.id is None:
                continue
            opportunity = opportunity_by_id.get(application.opportunity_id)
            if opportunity is None:
                opportunity = service.get_opportunity(
                    _EMAIL_ACTOR, application.opportunity_id
                )
            if _phrase(opportunity.company) in sender_companies:
                matched, reason = (
                    0.98,
                    "Exact sender contact and stored company matched the application.",
                )
            else:
                matched, reason = _named_entity_match(
                    text,
                    primary=opportunity.company,
                    secondary=opportunity.role_title,
                )
            if matched:
                candidates.append(
                    EmailAssociationCandidate(
                        "career",
                        "application",
                        application.id,
                        min(matched, 0.96),
                        f"Active application context matched: {reason}",
                    )
                )
        return tuple(candidates)

    def _school(
        self, text: str, sender_address: str
    ) -> tuple[EmailAssociationCandidate, ...]:
        del sender_address
        service = self.school_service
        if service is None:
            return ()
        candidates: list[EmailAssociationCandidate] = []
        courses = service.list_courses(_EMAIL_ACTOR, limit=300)
        for course in courses:
            if course.id is None:
                continue
            code = course.code.casefold()
            name = _phrase(course.name)
            instructor = _phrase(course.instructor or "")
            if _token_present(text, code):
                candidates.append(
                    EmailAssociationCandidate(
                        "school",
                        "course",
                        course.id,
                        0.99,
                        f"Message text exactly contained course code {course.code}.",
                    )
                )
            elif name and name in text:
                candidates.append(
                    EmailAssociationCandidate(
                        "school",
                        "course",
                        course.id,
                        0.93,
                        "Message text exactly contained a known course name.",
                    )
                )
            elif len(instructor) >= 5 and instructor in text:
                candidates.append(
                    EmailAssociationCandidate(
                        "school",
                        "course",
                        course.id,
                        0.85,
                        "Message text exactly contained the stored instructor name.",
                    )
                )

        for assignment in service.list_outstanding_assignments(_EMAIL_ACTOR, limit=300):
            if assignment.id is not None and _specific_phrase_in_text(assignment.title, text):
                candidates.append(
                    EmailAssociationCandidate(
                        "school",
                        "assignment",
                        assignment.id,
                        0.96,
                        "Message text exactly contained an outstanding assignment title.",
                    )
                )
        for exam in service.list_upcoming_exams(_EMAIL_ACTOR, days=365, limit=300):
            if exam.id is not None and _specific_phrase_in_text(exam.title, text):
                candidates.append(
                    EmailAssociationCandidate(
                        "school",
                        "exam",
                        exam.id,
                        0.96,
                        "Message text exactly contained an upcoming exam title.",
                    )
                )
        return tuple(candidates)

    def _shpe(
        self, text: str, sender_address: str
    ) -> tuple[EmailAssociationCandidate, ...]:
        service = self.shpe_service
        if service is None:
            return ()
        candidates: list[EmailAssociationCandidate] = []
        for contact in service.list_contacts(_EMAIL_ACTOR, limit=300):
            if contact.id is not None and contact.email.casefold() == sender_address:
                candidates.append(
                    EmailAssociationCandidate(
                        "shpe",
                        "contact",
                        contact.id,
                        1.0,
                        "Sender address exactly matched a known SHPE contact.",
                    )
                )
        for event in service.list_events(_EMAIL_ACTOR):
            if event.id is not None and _specific_phrase_in_text(event.name, text):
                candidates.append(
                    EmailAssociationCandidate(
                        "shpe",
                        "event",
                        event.id,
                        0.96,
                        "Message text exactly contained a known SHPE event name.",
                    )
                )
        for task in service.list_tasks(_EMAIL_ACTOR):
            if task.id is not None and _specific_phrase_in_text(task.title, text):
                candidates.append(
                    EmailAssociationCandidate(
                        "shpe",
                        "task",
                        task.id,
                        0.96,
                        "Message text exactly contained an open SHPE task title.",
                    )
                )
        return tuple(candidates)


class NullEmailAssociationResolver:
    def resolve(
        self, message: EmailMessage
    ) -> tuple[EmailAssociationCandidate, ...]:
        del message
        return ()


def _message_text(message: EmailMessage) -> str:
    sender = ""
    if message.sender is not None:
        sender = f"{message.sender.name} {message.sender.address}"
    return _phrase(
        "\n".join((sender, message.subject, message.snippet, message.plain_text))
    )


def _named_entity_match(
    text: str,
    *,
    primary: str,
    secondary: str,
) -> tuple[float, str]:
    primary_match = _specific_phrase_in_text(primary, text)
    secondary_match = _specific_phrase_in_text(secondary, text)
    if primary_match and secondary_match:
        return 0.97, "Company and role title both matched exact message text."
    if primary_match:
        return 0.92, "Company name matched exact message text."
    if secondary_match:
        return 0.88, "Role title matched exact message text."
    return 0.0, ""


def _specific_phrase_in_text(value: str, text: str) -> bool:
    phrase = _phrase(value)
    if len(phrase) < 4:
        return False
    if " " not in phrase:
        return _token_present(text, phrase)
    return phrase in text


def _token_present(text: str, token: str) -> bool:
    normalized = _phrase(token)
    if not normalized:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(normalized)}(?![a-z0-9])", text) is not None


def _phrase(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9@.+_-]+", " ", value.casefold()).split())


def _key(value: str) -> str:
    normalized = "_".join(value.casefold().replace("-", " ").split())
    if not normalized:
        raise ValueError("email association key cannot be empty")
    return normalized


def _deduplicated(
    candidates: list[EmailAssociationCandidate], minimum_confidence: float
) -> tuple[EmailAssociationCandidate, ...]:
    selected: dict[tuple[str, str, int], EmailAssociationCandidate] = {}
    for candidate in candidates:
        if candidate.confidence < minimum_confidence:
            continue
        key = (candidate.module, candidate.entity_type, candidate.entity_id)
        current = selected.get(key)
        if current is None or candidate.confidence > current.confidence:
            selected[key] = candidate
    grouped: dict[tuple[str, str], list[EmailAssociationCandidate]] = {}
    for candidate in selected.values():
        grouped.setdefault((candidate.module, candidate.entity_type), []).append(candidate)
    unambiguous: list[EmailAssociationCandidate] = []
    for group in grouped.values():
        ordered = sorted(group, key=lambda item: -item.confidence)
        if (
            len(ordered) > 1
            and ordered[0].confidence - ordered[1].confidence <= 0.02
        ):
            continue
        unambiguous.extend(ordered[:1] if len(ordered) > 1 else ordered)
    return tuple(
        sorted(
            unambiguous,
            key=lambda item: (
                -item.confidence,
                item.module,
                item.entity_type,
                item.entity_id,
            ),
        )
    )


__all__ = [
    "EmailAssociationCandidate",
    "EmailAssociationResolver",
    "NullEmailAssociationResolver",
    "PersonalOpsEmailAssociationResolver",
]
