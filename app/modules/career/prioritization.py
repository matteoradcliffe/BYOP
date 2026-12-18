from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from math import inf
from zoneinfo import ZoneInfo

from .models import (
    CareerApplication,
    CareerContact,
    CareerFollowUp,
    CareerInterview,
    CareerOpportunity,
)


class CareerPriorityKind(StrEnum):
    INTERVIEW = "interview"
    FOLLOWUP = "followup"
    APPLICATION_ACTION = "application_action"
    OPPORTUNITY_DEADLINE = "opportunity_deadline"
    STALE_APPLICATION = "stale_application"
    NETWORKING_FOLLOWUP = "networking_followup"
    PREPARING_APPLICATION = "preparing_application"


@dataclass(frozen=True, slots=True)
class CareerPriority:
    """One deterministic Career recommendation with human-readable evidence."""

    kind: CareerPriorityKind
    reference_id: int
    title: str
    reasons: tuple[str, ...]
    due_at: datetime | None = None
    due_date: date | None = None
    opportunity_id: int | None = None
    application_id: int | None = None
    contact_id: int | None = None
    interview_id: int | None = None
    followup_id: int | None = None
    _sort_key: tuple[object, ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        if isinstance(self.reference_id, bool) or self.reference_id < 1:
            raise ValueError("reference_id must be a positive integer")
        title = " ".join(self.title.split()).strip()
        reasons = tuple(reason.strip() for reason in self.reasons if reason.strip())
        if not title:
            raise ValueError("Career priority title cannot be empty")
        if not reasons:
            raise ValueError("Career priorities require at least one reason")
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "reasons", reasons)
        if self.due_at is not None:
            object.__setattr__(self, "due_at", _aware_utc(self.due_at, "due_at"))
        if isinstance(self.due_date, datetime):
            raise ValueError("due_date must be a date without a time")


_TERMINAL_APPLICATION_STATUSES = frozenset(
    {"accepted", "rejected", "withdrawn", "ghosted", "closed"}
)
_CLOSED_OPPORTUNITY_STATUSES = frozenset(
    {"applied", "closed", "no_longer_interested"}
)
_SCHEDULED_INTERVIEW_STATUSES = frozenset({"scheduled", "rescheduled"})
_MEANINGFUL_APPLICATION_STATUSES = frozenset(
    {
        "active",
        "submitted",
        "recruiter_screen",
        "interview",
        "technical_interview",
        "final_round",
        "offer",
    }
)


class CareerPriorityEngine:
    """Rank explicit local Career records without scores, AI, or side effects."""

    def __init__(
        self,
        *,
        stale_application_days: int,
        follow_up_due_soon_days: int,
        interview_urgent_hours: int,
        opportunity_deadline_warning_days: int,
    ) -> None:
        self.stale_application_days = _bounded_int(
            stale_application_days,
            "stale_application_days",
            minimum=1,
            maximum=365,
        )
        self.interview_urgent_hours = _bounded_int(
            interview_urgent_hours,
            "interview_urgent_hours",
            minimum=1,
            maximum=24 * 30,
        )
        self.follow_up_due_soon_days = _bounded_int(
            follow_up_due_soon_days,
            "follow_up_due_soon_days",
            minimum=1,
            maximum=90,
        )
        self.opportunity_deadline_warning_days = _bounded_int(
            opportunity_deadline_warning_days,
            "opportunity_deadline_warning_days",
            minimum=1,
            maximum=365,
        )

    def rank(
        self,
        *,
        opportunities: Sequence[CareerOpportunity],
        applications: Sequence[CareerApplication],
        interviews: Sequence[CareerInterview],
        followups: Sequence[CareerFollowUp],
        contacts: Sequence[CareerContact],
        latest_activity_by_application: Mapping[int, datetime],
        now: datetime,
        timezone: ZoneInfo | str,
        limit: int,
    ) -> tuple[CareerPriority, ...]:
        limit = _bounded_int(limit, "limit", minimum=1, maximum=100)
        now = _aware_utc(now, "now")
        zone = timezone if isinstance(timezone, ZoneInfo) else ZoneInfo(timezone)
        local_now = now.astimezone(zone)
        today = local_now.date()

        opportunity_by_id = {
            item.id: item for item in opportunities if getattr(item, "id", None) is not None
        }
        application_by_id = {
            item.id: item for item in applications if getattr(item, "id", None) is not None
        }
        contact_by_id = {
            item.id: item for item in contacts if getattr(item, "id", None) is not None
        }
        ranked: list[CareerPriority] = []
        applications_with_imminent_interviews: set[int] = set()

        # Tier 0: an imminent interview is the most time-sensitive Career action.
        urgent_cutoff = now + timedelta(hours=self.interview_urgent_hours)
        for interview in interviews:
            scheduled_at = _optional_datetime(interview, "scheduled_at")
            if (
                scheduled_at is None
                or _enum_value(getattr(interview, "status", ""))
                not in _SCHEDULED_INTERVIEW_STATUSES
                or scheduled_at < now
                or scheduled_at > urgent_cutoff
            ):
                continue
            interview_id = _record_id(interview, "interview")
            application = application_by_id.get(getattr(interview, "application_id", None))
            if application is not None and getattr(application, "id", None) is not None:
                applications_with_imminent_interviews.add(application.id)
            opportunity = (
                opportunity_by_id.get(getattr(application, "opportunity_id", None))
                if application is not None
                else None
            )
            title = f"Prepare for {_application_label(application, opportunity)} interview"
            reasons = [_interview_reason(scheduled_at, local_now)]
            preparation_status = _enum_value(
                getattr(interview, "preparation_status", "not_started")
            )
            if preparation_status != "ready":
                reasons.append(
                    "Interview preparation is incomplete "
                    f"({_label(preparation_status)})"
                )
            ranked.append(
                CareerPriority(
                    CareerPriorityKind.INTERVIEW,
                    interview_id,
                    title,
                    tuple(reasons),
                    due_at=scheduled_at,
                    opportunity_id=getattr(opportunity, "id", None),
                    application_id=getattr(application, "id", None),
                    interview_id=interview_id,
                    _sort_key=(0, scheduled_at.timestamp(), title.casefold(), interview_id),
                )
            )

        # Tier 1 and tier 5: explicit overdue follow-ups, then future networking work.
        for followup in followups:
            if _enum_value(getattr(followup, "status", "")) != "pending":
                continue
            due_at = _optional_datetime(followup, "due_at")
            if due_at is None:
                continue
            followup_id = _record_id(followup, "follow-up")
            contact_id = getattr(followup, "contact_id", None)
            is_overdue = due_at < now
            kind = (
                CareerPriorityKind.FOLLOWUP
                if is_overdue
                else CareerPriorityKind.NETWORKING_FOLLOWUP
            )
            due_days = (due_at.astimezone(zone).date() - today).days
            if not is_overdue and (
                contact_id is None or due_days > self.follow_up_due_soon_days
            ):
                continue
            contact = contact_by_id.get(contact_id)
            title = str(getattr(followup, "title", "Career follow-up"))
            reasons = (
                _overdue_reason(due_at, local_now)
                if is_overdue
                else _followup_reason(due_at, local_now, contact)
            )
            ranked.append(
                CareerPriority(
                    kind,
                    followup_id,
                    title,
                    (reasons,),
                    due_at=due_at,
                    application_id=getattr(followup, "application_id", None),
                    contact_id=contact_id,
                    interview_id=getattr(followup, "interview_id", None),
                    followup_id=followup_id,
                    _sort_key=(
                        1 if is_overdue else 5,
                        due_at.timestamp(),
                        title.casefold(),
                        followup_id,
                    ),
                )
            )

        applications_with_actions: set[int] = set()
        for application in applications:
            application_id = _record_id(application, "application")
            status = _enum_value(getattr(application, "status", ""))
            if status in _TERMINAL_APPLICATION_STATUSES:
                continue
            opportunity = opportunity_by_id.get(getattr(application, "opportunity_id", None))
            label = _application_label(application, opportunity)
            next_action = str(getattr(application, "next_action", "") or "").strip()
            action_due = _date_or_datetime(
                getattr(
                    application,
                    "next_action_due",
                    getattr(application, "next_action_due_at", None),
                ),
                "next_action_due",
            )
            if next_action and action_due is not None:
                applications_with_actions.add(application_id)
                due_timestamp = _deadline_timestamp(action_due, zone)
                ranked.append(
                    CareerPriority(
                        CareerPriorityKind.APPLICATION_ACTION,
                        application_id,
                        next_action,
                        (_due_reason("Application action", action_due, local_now),),
                        due_at=action_due if isinstance(action_due, datetime) else None,
                        due_date=action_due if isinstance(action_due, date) and not isinstance(action_due, datetime) else None,
                        opportunity_id=getattr(opportunity, "id", None),
                        application_id=application_id,
                        _sort_key=(2, due_timestamp, label.casefold(), application_id),
                    )
                )

        # Tier 3: only open opportunities inside the configured warning horizon.
        for opportunity in opportunities:
            if _enum_value(getattr(opportunity, "status", "")) in _CLOSED_OPPORTUNITY_STATUSES:
                continue
            deadline = _date_or_datetime(
                getattr(opportunity, "deadline", getattr(opportunity, "deadline_at", None)),
                "opportunity deadline",
            )
            if deadline is None:
                continue
            deadline_date = _local_date(deadline, zone)
            days = (deadline_date - today).days
            if days > self.opportunity_deadline_warning_days:
                continue
            opportunity_id = _record_id(opportunity, "opportunity")
            label = _opportunity_label(opportunity)
            ranked.append(
                CareerPriority(
                    CareerPriorityKind.OPPORTUNITY_DEADLINE,
                    opportunity_id,
                    f"Submit {label}",
                    (_deadline_reason(days),),
                    due_at=deadline if isinstance(deadline, datetime) else None,
                    due_date=deadline if isinstance(deadline, date) and not isinstance(deadline, datetime) else None,
                    opportunity_id=opportunity_id,
                    _sort_key=(
                        3,
                        _deadline_timestamp(deadline, zone),
                        label.casefold(),
                        opportunity_id,
                    ),
                )
            )

        # Tier 4: stale is advisory only. It never changes application state.
        for application in applications:
            application_id = _record_id(application, "application")
            status = _enum_value(getattr(application, "status", ""))
            if (
                application_id in applications_with_actions
                or application_id in applications_with_imminent_interviews
                or not _is_active_status(status)
            ):
                continue
            activity = latest_activity_by_application.get(application_id)
            if activity is None:
                activity = _first_datetime(application, "applied_at", "created_at")
            if activity is None:
                continue
            activity = _aware_utc(activity, "latest application activity")
            inactive_days = max(0, (today - activity.astimezone(zone).date()).days)
            if inactive_days < self.stale_application_days:
                continue
            opportunity = opportunity_by_id.get(getattr(application, "opportunity_id", None))
            label = _application_label(application, opportunity)
            ranked.append(
                CareerPriority(
                    CareerPriorityKind.STALE_APPLICATION,
                    application_id,
                    f"Check {label}",
                    (
                        f"No meaningful application activity for {inactive_days} days; "
                        "consider following up",
                    ),
                    opportunity_id=getattr(opportunity, "id", None),
                    application_id=application_id,
                    _sort_key=(
                        4,
                        activity.timestamp(),
                        label.casefold(),
                        application_id,
                    ),
                )
            )

        # Tier 6: preparing applications without a dated action remain visible last.
        for application in applications:
            application_id = _record_id(application, "application")
            if application_id in applications_with_actions or not _is_preparing(application):
                continue
            opportunity = opportunity_by_id.get(getattr(application, "opportunity_id", None))
            label = _application_label(application, opportunity)
            ranked.append(
                CareerPriority(
                    CareerPriorityKind.PREPARING_APPLICATION,
                    application_id,
                    f"Continue {label} application",
                    ("Application is still being prepared",),
                    opportunity_id=getattr(opportunity, "id", None),
                    application_id=application_id,
                    _sort_key=(6, inf, label.casefold(), application_id),
                )
            )

        return tuple(sorted(ranked, key=lambda item: item._sort_key)[:limit])


def _is_active_status(status: str) -> bool:
    return status in _MEANINGFUL_APPLICATION_STATUSES


def _is_preparing(application: object) -> bool:
    return "preparing" in {
        _enum_value(getattr(application, "status", "")),
        _enum_value(getattr(application, "current_stage", "")),
    }


def _application_label(application: object | None, opportunity: object | None) -> str:
    if opportunity is not None:
        return _opportunity_label(opportunity)
    if application is not None:
        title = str(getattr(application, "title", "Application") or "Application")
        return " ".join(title.split()).strip()
    return "career application"


def _opportunity_label(opportunity: object) -> str:
    company = " ".join(str(getattr(opportunity, "company", "Company")).split()).strip()
    role = " ".join(
        str(getattr(opportunity, "role_title", "Opportunity")).split()
    ).strip()
    return f"{company} - {role}"


def _label(value: str) -> str:
    return value.replace("_", " ").title()


def _interview_reason(scheduled_at: datetime, local_now: datetime) -> str:
    local_interview = scheduled_at.astimezone(local_now.tzinfo)
    days = (local_interview.date() - local_now.date()).days
    time_label = local_interview.strftime("%I:%M %p").lstrip("0")
    if days == 0:
        return f"Interview today at {time_label}"
    if days == 1:
        return f"Interview tomorrow at {time_label}"
    hours = max(1, int((scheduled_at - local_now.astimezone(UTC)).total_seconds() // 3600))
    return f"Interview in {hours} hours"


def _overdue_reason(due_at: datetime, local_now: datetime) -> str:
    local_due = due_at.astimezone(local_now.tzinfo)
    days = max(0, (local_now.date() - local_due.date()).days)
    if days == 0:
        return "Follow-up overdue today"
    return f"Follow-up overdue by {days} day{'s' if days != 1 else ''}"


def _followup_reason(due_at: datetime, local_now: datetime, contact: object | None) -> str:
    prefix = "Networking follow-up"
    if contact is not None:
        name = " ".join(str(getattr(contact, "name", "")).split()).strip()
        if name:
            prefix += f" with {name}"
    return _due_reason(prefix, due_at, local_now)


def _due_reason(label: str, value: date | datetime, local_now: datetime) -> str:
    local_date = _local_date(value, local_now.tzinfo)
    days = (local_date - local_now.date()).days
    if days < 0:
        count = abs(days)
        return f"{label} overdue by {count} day{'s' if count != 1 else ''}"
    if days == 0:
        return f"{label} due today"
    if days == 1:
        return f"{label} due tomorrow"
    return f"{label} due in {days} days"


def _deadline_reason(days: int) -> str:
    if days < 0:
        count = abs(days)
        return f"Opportunity deadline passed {count} day{'s' if count != 1 else ''} ago"
    if days == 0:
        return "Opportunity deadline today"
    if days == 1:
        return "Opportunity deadline tomorrow"
    return f"Opportunity deadline in {days} days"


def _local_date(value: date | datetime, timezone: ZoneInfo) -> date:
    return value.astimezone(timezone).date() if isinstance(value, datetime) else value


def _deadline_timestamp(value: date | datetime, timezone: ZoneInfo) -> float:
    if isinstance(value, datetime):
        return value.timestamp()
    return datetime.combine(value + timedelta(days=1), time.min, tzinfo=timezone).timestamp()


def _date_or_datetime(value: object, field_name: str) -> date | datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _aware_utc(value, field_name)
    if isinstance(value, date):
        return value
    raise ValueError(f"{field_name} must be a date or timezone-aware datetime")


def _optional_datetime(record: object, field_name: str) -> datetime | None:
    value = getattr(record, field_name, None)
    return None if value is None else _aware_utc(value, field_name)


def _first_datetime(record: object, *field_names: str) -> datetime | None:
    for field_name in field_names:
        value = getattr(record, field_name, None)
        if value is not None:
            return _aware_utc(value, field_name)
    return None


def _aware_utc(value: object, field_name: str) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _enum_value(value: object) -> str:
    return str(getattr(value, "value", value)).strip().casefold().replace("-", "_")


def _record_id(record: object, label: str) -> int:
    value = getattr(record, "id", None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Cannot prioritize an unpersisted {label}")
    return value


def _bounded_int(value: object, field_name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{field_name} must be from {minimum} to {maximum}")
    return value


__all__ = ["CareerPriority", "CareerPriorityEngine", "CareerPriorityKind"]
