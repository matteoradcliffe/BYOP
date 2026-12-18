from collections.abc import Mapping
import re

from app.application.personal_todos import MAX_TODO_ESTIMATE_MINUTES, typed_deadline


TODO_REPEAT_OPTIONS = {
    "none": "Does not repeat",
    "daily": "Daily",
    "weekly": "Weekly",
    "monthly": "Monthly",
}


def todo_schedule_from_fields(fields: Mapping[str, object]) -> dict[str, str | int | None]:
    if "due_date" in fields:
        due = typed_deadline(str(fields.get("due_date", "")), str(fields.get("due_time", "")))
    else:
        # Earlier Priorities clients submit a combined due_at field.
        due = str(fields.get("due_at", ""))

    choice = str(fields.get("reminder_choice", "none"))
    reminder = ""
    if choice == "custom":
        reminder = typed_deadline(str(fields.get("reminder_date", "")), str(fields.get("reminder_time", "")))
    schedule: dict[str, str | int | None] = {"due_at": due, "reminder_choice": choice, "reminder_at": reminder}
    if "repeat" in fields:
        schedule["repeat"] = str(fields["repeat"])
    # Missing on older clients means keep the estimate. An empty input clears it.
    if "estimate_minutes" in fields:
        value = str(fields["estimate_minutes"]).strip()
        if value and (not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= MAX_TODO_ESTIMATE_MINUTES):
            raise ValueError(f"Enter an estimate of 1 to {MAX_TODO_ESTIMATE_MINUTES:,} whole minutes.")
        schedule["estimate_minutes"] = int(value) if value else None
    return schedule
