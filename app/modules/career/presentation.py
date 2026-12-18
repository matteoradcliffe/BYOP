from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from app.core.commands import CommandResponse

if TYPE_CHECKING:
    from .models import (
        CareerApplication,
        CareerApplicationEvent,
        CareerArtifact,
        CareerContact,
        CareerContactAssociation,
        CareerFollowUp,
        CareerInterview,
        CareerOpportunity,
    )
    from .service import (
        CareerApplicationView,
        CareerInterviewView,
        CareerOverview,
    )


def render_career_overview(overview: CareerOverview) -> CommandResponse:
    applications = tuple(overview.active_applications)
    lines = [f"Active applications: {len(applications)}"]
    if overview.next_interview is None:
        lines.append("Next interview: None scheduled")
    else:
        view = overview.next_interview
        opportunity = view.opportunity
        interview = view.interview
        when = _datetime(interview.scheduled_at, overview.timezone_name)
        lines.append(
            "Next interview: "
            f"{_plain(opportunity.company, 80)} - "
            f"{_plain(opportunity.role_title, 100)} - {when}"
        )
    lines.append(f"Overdue follow-ups: {overview.overdue_followup_count}")

    priorities = tuple(overview.top_priorities)
    blocks = ["**Career**", "\n".join(lines)]
    if priorities:
        first = priorities[0]
        reasons = _reasons(first)
        detail = f"\nReason: {reasons[0]}" if reasons else ""
        blocks.append(f"**Next action**\n{_plain(first.title, 180)}{detail}")
    else:
        blocks.append("No urgent career action is currently recorded.")
    return CommandResponse(tuple(blocks))


def render_opportunities(
    opportunities: Sequence[CareerOpportunity],
    *,
    title: str = "Career - Opportunities",
    timezone_name: str,
) -> CommandResponse:
    values = tuple(opportunities)[:25]
    if not values:
        return CommandResponse(
            (f"**{_text(title, 100)}**", "No matching opportunities were found.")
        )
    return CommandResponse(
        (
            f"**{_text(title, 100)}**",
            "\n".join(_opportunity_line(value, timezone_name) for value in values),
        )
    )


def render_opportunity_result(
    opportunity: CareerOpportunity,
    *,
    action: str = "details",
    timezone_name: str,
) -> CommandResponse:
    lines = [_opportunity_line(opportunity, timezone_name, details=True)]
    return CommandResponse(
        (f"**Career opportunity {_text(action, 40).casefold()}**", *lines)
    )


def render_applications(
    applications: Sequence[CareerApplicationView],
    *,
    title: str = "Applications",
    timezone_name: str,
) -> CommandResponse:
    values = sorted(applications, key=lambda view: (view.opportunity.company.casefold(), view.opportunity.role_title.casefold(), view.application.id))
    if not values:
        return CommandResponse(
            (f"**{_text(title, 100)}**", "No active applications were found.")
        )
    return CommandResponse(
        (
            f"**{_text(title, 100)}**",
            "\n".join(_application_view_line(value, timezone_name) for value in values),
        )
    )


def render_application_result(
    application: CareerApplication,
    *,
    action: str = "details",
    opportunity: CareerOpportunity | None = None,
    timezone_name: str,
) -> CommandResponse:
    heading = (
        f"{_plain(opportunity.company, 80)} - "
        f"{_plain(opportunity.role_title, 120)}"
        if opportunity is not None
        else f"Opportunity #{application.opportunity_id}"
    )
    lines = [
        f"#{application.id} **{_text(heading, 220)}**",
        f"Status: {_label(application.status)}",
    ]
    if application.applied_at is not None:
        lines.append(f"Applied: {_temporal(application.applied_at, timezone_name)}")
    if application.next_action:
        due = (
            f" - due {_temporal(application.next_action_due_at, timezone_name)}"
            if application.next_action_due_at is not None
            else ""
        )
        lines.append(f"Next action: {_text(application.next_action, 240)}{due}")
    else:
        lines.append("Next action: None recorded")
    if application.resume_artifact_id is not None:
        lines.append(f"Resume artifact: #{application.resume_artifact_id}")
    if application.cover_letter_artifact_id is not None:
        lines.append(f"Cover-letter artifact: #{application.cover_letter_artifact_id}")
    if application.notes:
        lines.append(f"Notes: {_text(application.notes, 500)}")
    return CommandResponse(
        (
            f"**Career application {_text(action, 40).casefold()}**",
            "\n".join(lines),
        )
    )


def render_application_history(
    events: Sequence[CareerApplicationEvent],
    *,
    timezone_name: str,
) -> CommandResponse:
    values = tuple(events)[:50]
    if not values:
        return CommandResponse(
            ("**Application History**", "No application history was found.")
        )
    lines = []
    for event in values:
        transition = ""
        if event.from_status is not None or event.to_status is not None:
            transition = (
                f" - {_label(event.from_status) if event.from_status is not None else 'None'}"
                f" -> {_label(event.to_status) if event.to_status is not None else 'None'}"
            )
        note = f"\n  {_text(event.note, 350)}" if event.note else ""
        lines.append(
            f"- #{event.id} **{_label(event.event_type)}** - "
            f"{_datetime(event.occurred_at, timezone_name)}{transition}{note}"
        )
    return CommandResponse(("**Application History**", "\n".join(lines)))


def render_contacts(contacts: Sequence[CareerContact]) -> CommandResponse:
    values = tuple(contacts)[:25]
    if not values:
        return CommandResponse(("**Career Contacts**", "No contacts were found."))
    return CommandResponse(
        ("**Career Contacts**", "\n".join(_contact_line(value) for value in values))
    )


def render_contact_result(
    contact: CareerContact,
    *,
    action: str = "details",
) -> CommandResponse:
    return CommandResponse(
        (
            f"**Career contact {_text(action, 40).casefold()}**",
            _contact_line(contact, details=True),
        )
    )


def render_contact_association_result(
    association: CareerContactAssociation,
    *,
    action: str = "created",
) -> CommandResponse:
    targets = []
    if association.opportunity_id is not None:
        targets.append(f"opportunity #{association.opportunity_id}")
    if association.application_id is not None:
        targets.append(f"application #{association.application_id}")
    details = (
        f"Contact #{association.contact_id} - {_label(association.relationship_type)} - "
        + ", ".join(targets)
    )
    return CommandResponse(
        (f"**Career contact link {_text(action, 40).casefold()}**", details)
    )


def render_interviews(
    interviews: Sequence[CareerInterviewView],
    *,
    title: str = "Interviews",
    timezone_name: str,
) -> CommandResponse:
    values = tuple(interviews)[:25]
    if not values:
        return CommandResponse(
            (f"**{_text(title, 100)}**", "No upcoming interviews were found.")
        )
    return CommandResponse(
        (
            f"**{_text(title, 100)}**",
            "\n".join(_interview_view_line(value, timezone_name) for value in values),
        )
    )


def render_interview_result(
    interview: CareerInterview,
    *,
    action: str = "details",
    timezone_name: str,
) -> CommandResponse:
    return CommandResponse(
        (
            f"**Career interview {_text(action, 40).casefold()}**",
            _interview_line(interview, timezone_name, details=True),
        )
    )


def render_followups(
    followups: Sequence[CareerFollowUp],
    *,
    title: str = "Follow-ups",
    timezone_name: str,
) -> CommandResponse:
    values = tuple(followups)[:25]
    if not values:
        return CommandResponse(
            (f"**{_text(title, 100)}**", "No actionable follow-ups were found.")
        )
    return CommandResponse(
        (
            f"**{_text(title, 100)}**",
            "\n".join(_followup_line(value, timezone_name) for value in values),
        )
    )


def render_followup_result(
    followup: CareerFollowUp,
    *,
    action: str = "details",
    timezone_name: str,
) -> CommandResponse:
    return CommandResponse(
        (
            f"**Career follow-up {_text(action, 40).casefold()}**",
            _followup_line(followup, timezone_name, details=True),
        )
    )


def render_artifacts(artifacts: Sequence[CareerArtifact]) -> CommandResponse:
    values = tuple(artifacts)[:25]
    if not values:
        return CommandResponse(("**Career Artifacts**", "No artifact metadata was found."))
    return CommandResponse(
        ("**Career Artifacts**", "\n".join(_artifact_line(value) for value in values))
    )


def render_artifact_result(
    artifact: CareerArtifact,
    *,
    action: str = "details",
) -> CommandResponse:
    return CommandResponse(
        (
            f"**Career artifact {_text(action, 40).casefold()}**",
            _artifact_line(artifact, details=True),
            "Metadata only; no document body was read, indexed, or uploaded.",
        )
    )


def render_career_priorities(priorities: Sequence[Any]) -> CommandResponse:
    values = tuple(priorities)[:20]
    if not values:
        return CommandResponse(
            ("**Career Priorities**", "No current career priorities were found.")
        )
    lines = []
    for index, priority in enumerate(values, start=1):
        reasons = _reasons(priority)
        reason = f"\n   Reason: {_text('; '.join(reasons), 400)}" if reasons else ""
        lines.append(f"{index}. **{_text(priority.title, 180)}**{reason}")
    return CommandResponse(("**Career Priorities**", "\n".join(lines)))


def _opportunity_line(
    opportunity: CareerOpportunity,
    timezone_name: str,
    *,
    details: bool = False,
) -> str:
    line = (
        f"- #{opportunity.id} **{_text(opportunity.company, 100)} - "
        f"{_text(opportunity.role_title, 140)}** - "
        f"{_label(opportunity.status)} - {_label(opportunity.interest_level)} interest"
    )
    if opportunity.deadline is not None:
        line += f" - Deadline {_temporal(opportunity.deadline, timezone_name)}"
    if details:
        line += f"\nType: {_label(opportunity.opportunity_type)} - Source: {_text(opportunity.source, 120)}"
        if opportunity.location:
            line += f"\nLocation: {_text(opportunity.location, 160)}"
        if opportunity.work_mode:
            line += f" - {_label(opportunity.work_mode)}"
        if opportunity.source_url:
            line += f"\nSource URL: {_plain(opportunity.source_url, 500)}"
        if opportunity.external_reference:
            line += f"\nExternal reference: {_text(opportunity.external_reference, 200)}"
        if opportunity.compensation_notes:
            line += f"\nCompensation: {_text(opportunity.compensation_notes, 300)}"
        if opportunity.description_notes:
            line += f"\nNotes: {_text(opportunity.description_notes, 500)}"
    return line


def _application_view_line(
    view: CareerApplicationView,
    timezone_name: str,
) -> str:
    application = view.application
    opportunity = view.opportunity
    line = (
        f"- **{_text(opportunity.company, 100)} - "
        f"{_text(opportunity.role_title, 140)}**\n"
        f"  Status: {_label(application.status)}"
    )
    if application.next_action:
        line += f" - Next action: {_text(application.next_action, 220)}"
        if application.next_action_due_at is not None:
            line += f" ({_temporal(application.next_action_due_at, timezone_name)})"
    if view.inactive_days is not None and view.inactive_days > 0:
        suffix = "day" if view.inactive_days == 1 else "days"
        line += f"\n  No meaningful activity for {view.inactive_days} {suffix}."
    return line


def _contact_line(contact: CareerContact, *, details: bool = False) -> str:
    line = f"- #{contact.id} **{_text(contact.name, 140)}** - {_label(contact.contact_type)}"
    if contact.company:
        line += f" - {_text(contact.company, 100)}"
    if contact.role:
        line += f" ({_text(contact.role, 100)})"
    if details:
        if contact.email:
            line += f"\nEmail: {_plain(contact.email, 200)}"
        if contact.phone:
            line += f"\nPhone: {_plain(contact.phone, 80)}"
        if contact.linkedin_url:
            line += f"\nLinkedIn: {_plain(contact.linkedin_url, 500)}"
        if contact.notes:
            line += f"\nNotes: {_text(contact.notes, 500)}"
    return line


def _interview_view_line(
    view: CareerInterviewView,
    timezone_name: str,
) -> str:
    interview = view.interview
    opportunity = view.opportunity
    line = (
        f"- #{interview.id} **{_text(opportunity.company, 100)} - "
        f"{_text(opportunity.role_title, 140)}**\n"
        f"  {_label(interview.interview_type)} - "
        f"{_datetime(interview.scheduled_at, timezone_name)} - "
        f"{_label(interview.status)}"
    )
    if interview.duration_minutes is not None:
        line += f" - {interview.duration_minutes} min"
    if view.interviewer is not None:
        line += f"\n  Interviewer: {_text(view.interviewer.name, 140)}"
    if interview.location_or_link:
        line += f"\n  Location/link: {_plain(interview.location_or_link, 300)}"
    preparation_status = getattr(interview, "preparation_status", None)
    if preparation_status is not None:
        line += f"\n  Preparation: {_label(preparation_status)}"
    return line


def _interview_line(
    interview: CareerInterview,
    timezone_name: str,
    *,
    details: bool = False,
) -> str:
    line = (
        f"- #{interview.id} Application #{interview.application_id} - "
        f"{_label(interview.interview_type)} - "
        f"{_datetime(interview.scheduled_at, timezone_name)} - "
        f"{_label(interview.status)}"
    )
    if interview.duration_minutes is not None:
        line += f" - {interview.duration_minutes} min"
    if details:
        preparation_status = getattr(interview, "preparation_status", None)
        if preparation_status is not None:
            line += f"\nPreparation: {_label(preparation_status)}"
        for field_name, label in (
            ("company_research", "Company research"),
            ("role_research", "Role research"),
            ("behavioral_stories", "Behavioral stories"),
            ("technical_topics", "Technical topics"),
            ("questions_to_ask", "Questions to ask"),
            ("logistics", "Logistics"),
            ("preparation_notes", "Preparation notes"),
            ("outcome_notes", "Outcome notes"),
        ):
            value = getattr(interview, field_name, None)
            if value:
                line += f"\n{label}: {_text(value, 500)}"
    return line


def _followup_line(
    followup: CareerFollowUp,
    timezone_name: str,
    *,
    details: bool = False,
) -> str:
    line = (
        f"- #{followup.id} **{_text(followup.title, 180)}** - "
        f"{_label(followup.status)} - due {_temporal(followup.due_at, timezone_name)}"
    )
    relationships = []
    if followup.application_id is not None:
        relationships.append(f"application #{followup.application_id}")
    if followup.contact_id is not None:
        relationships.append(f"contact #{followup.contact_id}")
    if followup.interview_id is not None:
        relationships.append(f"interview #{followup.interview_id}")
    if relationships:
        line += "\n  " + ", ".join(relationships)
    if details and followup.notes:
        line += f"\nNotes: {_text(followup.notes, 500)}"
    return line


def _artifact_line(artifact: CareerArtifact, *, details: bool = False) -> str:
    line = (
        f"- #{artifact.id} **{_text(artifact.label, 160)}** - "
        f"{_label(artifact.artifact_type)} - version {_text(artifact.version, 80)}"
    )
    if details and artifact.file_reference:
        line += f"\nFile reference: {_plain(artifact.file_reference, 500)}"
    if details and artifact.notes:
        line += f"\nNotes: {_text(artifact.notes, 500)}"
    return line


def _reasons(priority: Any) -> tuple[str, ...]:
    raw = getattr(priority, "reasons", ())
    if isinstance(raw, str):
        return (raw,) if raw.strip() else ()
    return tuple(str(value) for value in raw if str(value).strip())


def _temporal(value: date | datetime, timezone_name: str) -> str:
    if isinstance(value, datetime):
        return _datetime(value, timezone_name)
    return value.strftime("%b %d, %Y")


def _datetime(value: datetime, timezone_name: str) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("displayed datetimes must be timezone-aware")
    local = value.astimezone(ZoneInfo(timezone_name))
    return local.strftime("%a, %b %d at %I:%M %p").replace(" 0", " ")


def _label(value: object) -> str:
    raw = getattr(value, "value", value)
    return _text(str(raw).replace("_", " ").title(), 100)


def _plain(value: object, limit: int) -> str:
    return " ".join(str(value).split())[:limit]


def _text(value: object, limit: int) -> str:
    return re.sub(r"([\\`*_~|\[\]])", r"\\\1", _plain(value, limit))


__all__ = [
    "render_application_history",
    "render_application_result",
    "render_applications",
    "render_artifact_result",
    "render_artifacts",
    "render_career_overview",
    "render_career_priorities",
    "render_contact_association_result",
    "render_contact_result",
    "render_contacts",
    "render_followup_result",
    "render_followups",
    "render_interview_result",
    "render_interviews",
    "render_opportunities",
    "render_opportunity_result",
]
