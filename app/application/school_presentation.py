from __future__ import annotations

from datetime import date

from app.core.commands import CommandResponse

from .school_calendar import StudyWindowContext


def append_study_windows(
    response: CommandResponse,
    context: StudyWindowContext,
) -> CommandResponse:
    """Append Calendar-derived availability only when the provider read succeeded."""

    if context.status != "available":
        return response
    return CommandResponse(response.blocks + (_window_block(context),))


def render_study_windows(context: StudyWindowContext) -> CommandResponse:
    if context.status == "disabled":
        detail = "Calendar is disabled; School priorities remain available."
    elif context.status == "unavailable":
        detail = "Calendar is temporarily unavailable; no availability was inferred."
    else:
        detail = _window_block(context)
    return CommandResponse(("**Available Study Windows**", detail))


def _window_block(context: StudyWindowContext) -> str:
    label = _date_label(context.local_date)
    if not context.windows:
        return f"**Calendar availability - {label}**\nNo open configured study windows."
    lines = [f"**Calendar availability - {label}**"]
    for window in context.windows:
        start = window.starts_at.strftime("%I:%M %p").lstrip("0")
        end = window.ends_at.strftime("%I:%M %p").lstrip("0")
        lines.append(
            f"- {start}-{end} - {_duration(window.duration_minutes)}"
        )
    lines.append("Read-only availability; no Calendar event was created.")
    return "\n".join(lines)


def _date_label(value: date) -> str:
    return value.strftime("%a, %b %d").replace(" 0", " ")


def _duration(minutes: int) -> str:
    hours, remaining = divmod(minutes, 60)
    values: list[str] = []
    if hours:
        values.append(f"{hours}h")
    if remaining:
        values.append(f"{remaining}m")
    return " ".join(values) or "0m"


__all__ = ["append_study_windows", "render_study_windows"]
