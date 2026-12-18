from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext, ActorSource
from app.core.modules import MorningItem, MorningSection

from .models import ShpeEvent, ShpeTask, TaskPriority
from .service import SHPEApplicationService


_MORNING_ACTOR = ActorContext(
    actor_id="shpe-morning",
    display_name="SHPE morning contributor",
    source=ActorSource.SYSTEM,
)


class SHPEMorningContributor:
    """Surface a bounded set of SHPE items that require attention today."""

    name = "shpe"
    title = "SHPE"
    priority = 20

    def __init__(
        self,
        service: SHPEApplicationService,
        *,
        max_items: int = 5,
        imminent_event_days: int = 3,
    ) -> None:
        if max_items < 1:
            raise ValueError("max_items must be positive")
        if imminent_event_days < 1:
            raise ValueError("imminent_event_days must be positive")
        self.service = service
        self.max_items = max_items
        self.imminent_event_days = imminent_event_days

    def build_morning_section(self) -> MorningSection | None:
        view = self.service.week(
            _MORNING_ACTOR,
            days=7,
            event_limit=max(self.max_items, 10),
            task_limit=max(self.max_items * 4, 20),
        )
        now = view.generated_at
        timezone = ZoneInfo(view.timezone_name)
        today = now.astimezone(timezone).date()

        items: list[MorningItem] = []
        seen_tasks: set[tuple[str, int | str]] = set()

        def add_task(task: ShpeTask, category: str) -> None:
            key = ("task", task.id if task.id is not None else task.title.casefold())
            if key in seen_tasks or len(items) >= self.max_items:
                return
            seen_tasks.add(key)
            items.append(self._task_item(task, category, now, timezone))

        for task in view.overdue_tasks:
            add_task(task, "Overdue")
        for task in view.attention_tasks:
            if task.priority in {TaskPriority.URGENT, TaskPriority.HIGH}:
                add_task(task, task.priority.value.title())
        for task in view.attention_tasks:
            if (
                task.due_at is not None
                and task.due_at.astimezone(timezone).date() == today
            ):
                add_task(task, "Due today")

        event_cutoff = today + self._days(self.imminent_event_days)
        for event in view.events:
            if len(items) >= self.max_items:
                break
            if event.starts_at.astimezone(timezone).date() <= event_cutoff:
                items.append(self._event_item(event, now, timezone))

        for task in view.attention_tasks:
            add_task(task, "Due soon")

        if not items:
            return None
        return MorningSection(
            module=self.name,
            title=self.title,
            items=tuple(items),
            priority=self.priority,
        )

    @staticmethod
    def _task_item(
        task: ShpeTask,
        category: str,
        now: datetime,
        timezone: ZoneInfo,
    ) -> MorningItem:
        details = [category]
        if task.due_at is not None:
            due_date = task.due_at.astimezone(timezone).date()
            difference = (due_date - now.astimezone(timezone).date()).days
            if difference < 0:
                count = abs(difference)
                details[0] = f"{count} day{'s' if count != 1 else ''} overdue"
            elif difference == 0:
                if category.casefold() == "due today":
                    details[0] = "Due today"
                else:
                    details.append("due today")
            elif difference == 1:
                details.append("due tomorrow")
            else:
                details.append(f"due {task.due_at.astimezone(timezone).strftime('%a')}")
        if task.owner:
            details.append(task.owner)
        if task.event_id is not None:
            details.append(f"event #{task.event_id}")
        return MorningItem(title=f"Task: {task.title}", detail=" - ".join(details))

    @staticmethod
    def _event_item(
        event: ShpeEvent,
        now: datetime,
        timezone: ZoneInfo,
    ) -> MorningItem:
        local_start = event.starts_at.astimezone(timezone)
        difference = (local_start.date() - now.astimezone(timezone).date()).days
        if difference == 0:
            when = "Today"
        elif difference == 1:
            when = "Tomorrow"
        else:
            when = f"In {difference} days"
        details = [when, local_start.strftime("%I:%M %p").lstrip("0")]
        if event.location:
            details.append(event.location)
        return MorningItem(title=f"Event: {event.name}", detail=" - ".join(details))

    @staticmethod
    def _days(value: int) -> timedelta:
        return timedelta(days=value)


__all__ = ["SHPEMorningContributor"]
