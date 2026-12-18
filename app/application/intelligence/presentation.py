from __future__ import annotations

from datetime import datetime, timedelta
from dataclasses import replace

from app.core.commands import CommandResponse

from .models import TimelineItem, UnifiedActionItem, UnifiedReport


def render_priorities(report: UnifiedReport) -> CommandResponse:
    header = f"**Priorities - {report.generated_at.strftime('%B %d, %Y')}**"
    if not report.priorities:
        blocks = [header, "No actionable priorities are available right now."]
    else:
        blocks = [header]
        blocks.extend(
            _action(item, index) for index, item in enumerate(report.priorities, 1)
        )
    blocks.extend(_unavailable(report.unavailable_modules))
    return CommandResponse(tuple(blocks))


def render_next(report: UnifiedReport) -> CommandResponse:
    header = "**Do Next**"
    if not report.priorities:
        blocks = [header, "No actionable next step is available right now."]
    else:
        blocks = [header, _action(report.priorities[0], None)]
    blocks.extend(_unavailable(report.unavailable_modules))
    return CommandResponse(tuple(blocks))


def render_today(report: UnifiedReport) -> CommandResponse:
    return _daily(report, greeting=False)


def render_daily(today: UnifiedReport, tomorrow: UnifiedReport, *, career_blocks=(), class_today=(), class_tomorrow=()) -> CommandResponse:
    # The user tracks ordinary tasks on paper; daily keeps schedule, study
    # preparation, and class support without duplicating separate module pages.
    first = _daily(replace(today, news=(), priorities=()), greeting=False, concise=True)
    second = _daily(replace(tomorrow, news=(), priorities=()), greeting=False, concise=True)
    news_blocks = []
    for item in today.news:
        detail = item.daily_detail or item.detail
        if item.editorial:
            news_blocks.append(f"**{item.title}**\n\n{detail}")
        else:
            source = f"\n[Read source]({item.url})" if item.url else ""
            news_blocks.append(
                f"**Market & World**\n**{_short(item.title, 180)}**\n{detail}{source}"
            )
    blocks = [
        *first.blocks,
        *class_today,
        *career_blocks,
        *second.blocks,
        *class_tomorrow,
        *news_blocks,
    ]
    return CommandResponse(tuple(blocks), single_message=True)


def render_morning_2(report: UnifiedReport) -> CommandResponse:
    return _daily(report, greeting=True)


def _daily(report: UnifiedReport, *, greeting: bool, concise: bool = False) -> CommandResponse:
    title = "Good morning" if greeting else report.title
    report_date = report.generated_at
    if report.title.casefold() == "tomorrow":
        report_date = report_date + timedelta(days=1)
    blocks = [f"**{title} - {report_date.strftime('%B %d, %Y')}**"]
    if concise and not report.timeline and "calendar" not in report.unavailable_modules:
        blocks.append("No calendar events scheduled.")
    if report.timeline:
        blocks.append(
            "**Schedule**\n" + "\n".join(_timeline(item, report.generated_at) for item in report.timeline)
        )
    if report.priorities:
        lines = ["**To do**" if concise else "**Top Priorities**"]
        lines.extend(_compact_action(item) if concise else _action(item, index) for index, item in enumerate(report.priorities, 1))
        blocks.append("\n\n".join(lines))
    if report.attention_items:
        blocks.append(
            "**Needs Attention**\n" + "\n".join(
                f"- {_short(item.title, 180)}: {_short(item.reason, 300)}"
                for item in report.attention_items
            )
        )
    if report.fitness_action is not None:
        workout = report.fitness_action.title
        if concise:
            workout = workout.removeprefix("Complete today's ").removeprefix("Complete tomorrow's ")
        blocks.append(f"**Fitness**\n- {_short(workout, 200)}" + (
            "" if concise else f"\n  {_short(report.fitness_action.reason, 300)}"
        ))
    if report.news and report.title.casefold() != "tomorrow":
        for item in report.news:
            if item.editorial:
                blocks.append(f"**{item.title}**\n\n{item.detail}")
            else:
                source = f"\n[Read source]({item.url})" if item.url else ""
                blocks.append(f"**Market & World**\n**{_short(item.title, 180)}**\n{item.detail}{source}")
    if len(blocks) == 1:
        blocks.append("No schedule or actionable priorities are available right now.")
    blocks.extend(_unavailable(report.unavailable_modules))
    return CommandResponse(tuple(blocks))


def _compact_action(item: UnifiedActionItem) -> str:
    timing = " — overdue" if item.urgency.value == "overdue" else ""
    return f"- {_short(item.title, 220)}{timing}"


def _action(item: UnifiedActionItem, index: int | None) -> str:
    prefix = f"{index}. " if index is not None else ""
    sources = ", ".join(_module_label(source.module) for source in item.sources)
    lines = [
        f"**{prefix}{_short(item.title, 220)}**",
        f"{item.priority.value.title()} - {item.urgency.value.replace('_', ' ').title()} - {sources}",
        f"Why now: {_short(item.reason, 500)}",
    ]
    if item.estimated_minutes is not None:
        lines.append(f"Estimated: {item.estimated_minutes}m")
    if item.availability is not None:
        lines.append(f"Availability: {_short(item.availability.reason, 360)}")
    if item.knowledge_references:
        lines.append("Useful cited evidence:")
        lines.extend(
            _citation(reference, position)
            for position, reference in enumerate(item.knowledge_references, 1)
        )
    return "\n".join(lines)


def _citation(reference, position: int) -> str:
    label = f"[{position}] {_short(reference.label, 280)}"
    if not reference.source_reference:
        return label
    return f"{label}\n    Source: {_short(reference.source_reference, 700)}"


def _timeline(item: TimelineItem, now: datetime) -> str:
    if item.all_day:
        timing = "All day"
    else:
        start = item.starts_at.astimezone(now.tzinfo)
        end = item.ends_at.astimezone(now.tzinfo)
        timing = f"{start.strftime('%I:%M %p').lstrip('0')} - {end.strftime('%I:%M %p').lstrip('0')}"
        if item.title.startswith("DUE · "):
            timing = start.strftime('%I:%M %p').lstrip('0')
    location = f" - {_short(item.location, 100)}" if item.location else ""
    return f"- {timing} - {_short(item.title, 180)}{location}"


def _unavailable(modules: tuple[str, ...]) -> tuple[str, ...]:
    if not modules:
        return ()
    labels = ", ".join(_module_label(module) for module in modules)
    return (f"Some context is temporarily unavailable: {labels}.",)


def _module_label(value: str) -> str:
    return "SHPE" if value == "shpe" else value.title()


def _short(value: str, maximum: int) -> str:
    cleaned = " ".join(value.replace("`", "'").split()).strip()
    if len(cleaned) <= maximum:
        return cleaned
    return cleaned[: maximum - 3].rsplit(" ", 1)[0] + "..."


__all__ = ["render_daily", "render_morning_2", "render_next", "render_priorities", "render_today"]
