from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.commands import CommandResponse

from .models import ShpeContact, ShpeEvent, ShpeTask, TaskPriority
from .service import ChecklistApplication, SHPEOverview, SHPEWeekView


def render_shpe_overview(overview: SHPEOverview) -> CommandResponse:
    header = "**SHPE Overview**"
    counts = (
        f"{len(overview.upcoming_events)} upcoming event(s) - "
        f"{len(overview.outstanding_tasks)} task(s) shown - "
        f"{len(overview.overdue_tasks)} overdue"
    )
    blocks = [header, counts]
    if overview.upcoming_events:
        blocks.append(
            _render_event_group(
                "Next events",
                overview.upcoming_events,
                overview.generated_at,
                overview.timezone_name,
            )
        )
    if overview.outstanding_tasks:
        blocks.append(
            _render_task_group(
                "Tasks needing attention",
                overview.outstanding_tasks,
                overview.generated_at,
                overview.timezone_name,
            )
        )
    if not overview.upcoming_events and not overview.outstanding_tasks:
        blocks.append("No upcoming SHPE events or outstanding tasks were found.")
    return CommandResponse(tuple(blocks))


def render_shpe_week(view: SHPEWeekView) -> CommandResponse:
    blocks = ["**SHPE - This Week**"]
    if view.overdue_tasks:
        blocks.append(
            _render_task_group(
                "Overdue",
                view.overdue_tasks,
                view.generated_at,
                view.timezone_name,
            )
        )
    if view.attention_tasks:
        blocks.append(
            _render_task_group(
                "Tasks needing attention",
                view.attention_tasks,
                view.generated_at,
                view.timezone_name,
            )
        )
    if view.events:
        blocks.append(
            _render_event_group(
                "Events",
                view.events,
                view.generated_at,
                view.timezone_name,
            )
        )
    if not view.overdue_tasks and not view.attention_tasks and not view.events:
        blocks.append("Nothing needs SHPE attention over the next seven days.")
    return CommandResponse(tuple(blocks))


def render_shpe_events(
    events: Sequence[ShpeEvent],
    *,
    timezone_name: str,
    now: datetime,
) -> CommandResponse:
    if not events:
        return CommandResponse(
            ("**Upcoming SHPE Events**", "No upcoming SHPE events were found.")
        )
    return CommandResponse(
        (
            "**Upcoming SHPE Events**",
            _render_event_group("Events", events, now, timezone_name),
        )
    )


def render_shpe_tasks(
    tasks: Sequence[ShpeTask],
    *,
    timezone_name: str,
    now: datetime,
) -> CommandResponse:
    if not tasks:
        return CommandResponse(
            ("**Outstanding SHPE Tasks**", "No outstanding SHPE tasks were found.")
        )
    return CommandResponse(
        (
            "**Outstanding SHPE Tasks**",
            _render_task_group("Tasks", tasks, now, timezone_name),
        )
    )


def render_event_result(
    event: ShpeEvent,
    *,
    action: str,
    timezone_name: str,
) -> CommandResponse:
    local_start = event.starts_at.astimezone(ZoneInfo(timezone_name))
    location = f" - {_text(event.location, 100)}" if event.location else ""
    return CommandResponse(
        (
            f"**SHPE event {action.strip().casefold()}**",
            (
                f"#{event.id} **{_text(event.name, 160)}** - "
                f"{local_start.strftime('%a, %b %d at %I:%M %p').replace(' 0', ' ')}"
                f"{location} - {_label(event.status.value)}"
            ),
        )
    )


def render_task_result(
    task: ShpeTask,
    *,
    action: str,
    timezone_name: str,
    now: datetime,
) -> CommandResponse:
    return CommandResponse(
        (
            f"**SHPE task {action.strip().casefold()}**",
            _render_task_line(task, now, timezone_name),
        )
    )


def render_contact_result(contact: ShpeContact, *, action: str) -> CommandResponse:
    details = [
        _label(contact.category.value),
        _text(contact.role, 80),
        _text(contact.organization, 100),
    ]
    return CommandResponse(
        (
            f"**SHPE contact {action.strip().casefold()}**",
            f"#{contact.id} **{_text(contact.name, 140)}** - "
            + " - ".join(detail for detail in details if detail),
        )
    )


def render_template_application(result: ChecklistApplication) -> CommandResponse:
    duplicate_note = (
        f" {result.skipped_duplicates} existing item(s) were left unchanged."
        if result.skipped_duplicates
        else ""
    )
    return CommandResponse(
        (
            "**SHPE checklist applied**",
            (
                f"Added {len(result.created_tasks)} **{_text(result.template_name, 80)}** "
                f"task(s) to event #{result.event.id} **{_text(result.event.name, 140)}**."
                f"{duplicate_note}"
            ),
        )
    )


def _render_event_group(
    title: str,
    events: Sequence[ShpeEvent],
    now: datetime,
    timezone_name: str,
) -> str:
    lines = [f"**{_text(title, 80)}**"]
    lines.extend(_render_event_line(event, now, timezone_name) for event in events)
    return "\n".join(lines)


def _render_event_line(
    event: ShpeEvent, now: datetime, timezone_name: str
) -> str:
    timezone = ZoneInfo(timezone_name)
    local_now = now.astimezone(timezone)
    local_start = event.starts_at.astimezone(timezone)
    date_text = _relative_date(local_start, local_now)
    time_text = local_start.strftime("%I:%M %p").lstrip("0")
    location = f" - {_text(event.location, 80)}" if event.location else ""
    return (
        f"- **{_text(event.name, 150)}** - {date_text} at {time_text}{location} "
        f"- {_label(event.status.value)}"
    )


def _render_task_group(
    title: str,
    tasks: Sequence[ShpeTask],
    now: datetime,
    timezone_name: str,
) -> str:
    lines = [f"**{_text(title, 80)}**"]
    lines.extend(_render_task_line(task, now, timezone_name) for task in tasks)
    return "\n".join(lines)


def _render_task_line(
    task: ShpeTask, now: datetime, timezone_name: str
) -> str:
    priority = _label(task.priority.value)
    due = _due_text(task, now, timezone_name)
    owner = f" - {_text(task.owner, 70)}" if task.owner else ""
    event = f" - event #{task.event_id}" if task.event_id is not None else ""
    marker = "!" if task.priority in {TaskPriority.URGENT, TaskPriority.HIGH} else "-"
    return (
        f"{marker} **{_text(task.title, 150)}** - {priority} - {due}{owner}{event}"
    )


def _due_text(task: ShpeTask, now: datetime, timezone_name: str) -> str:
    if task.due_at is None:
        return "no due date"
    timezone = ZoneInfo(timezone_name)
    local_now = now.astimezone(timezone)
    due = task.due_at.astimezone(timezone)
    difference = (due.date() - local_now.date()).days
    if difference < 0:
        count = abs(difference)
        return f"{count} day{'s' if count != 1 else ''} overdue"
    if difference == 0:
        return "due today"
    if difference == 1:
        return "due tomorrow"
    if difference <= 7:
        return f"due {due.strftime('%A')}"
    return f"due {due.strftime('%b %d')}"


def _relative_date(value: datetime, now: datetime) -> str:
    difference = (value.date() - now.date()).days
    if difference == 0:
        return "Today"
    if difference == 1:
        return "Tomorrow"
    if 1 < difference <= 6:
        return value.strftime("%A")
    return value.strftime("%a, %b %d")


def _label(value: str) -> str:
    return value.replace("_", " ").title()


def _text(value: str, limit: int) -> str:
    normalized = " ".join(value.split())
    if len(normalized) > limit:
        normalized = normalized[: max(1, limit - 3)].rsplit(" ", 1)[0] + "..."
    return re.sub(r"([\\`*_~|\[\]])", r"\\\1", normalized)


__all__ = [
    "render_contact_result",
    "render_event_result",
    "render_shpe_events",
    "render_shpe_overview",
    "render_shpe_tasks",
    "render_shpe_week",
    "render_task_result",
    "render_template_application",
]
