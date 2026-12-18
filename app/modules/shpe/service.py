from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from app.core.actors import ActorContext, OwnerAuthorizationPolicy

from .config import SHPEConfig, normalize_template_name
from .models import (
    ContactCategory,
    EventStatus,
    EventType,
    ShpeContact,
    ShpeEvent,
    ShpeTask,
    TaskPriority,
    TaskStatus,
)


_OPEN_EVENT_STATUSES = {
    EventStatus.IDEA,
    EventStatus.PLANNING,
    EventStatus.CONFIRMED,
}
_OPEN_TASK_STATUSES = {
    TaskStatus.TODO,
    TaskStatus.IN_PROGRESS,
    TaskStatus.BLOCKED,
}
_PRIORITY_RANK = {
    TaskPriority.URGENT: 0,
    TaskPriority.HIGH: 1,
    TaskPriority.NORMAL: 2,
    TaskPriority.LOW: 3,
}


class SHPERepositoryProtocol(Protocol):
    def create_event(self, event: ShpeEvent) -> ShpeEvent: ...

    def get_event(self, event_id: int) -> ShpeEvent: ...

    def update_event(self, event: ShpeEvent) -> ShpeEvent: ...

    def list_events(self) -> tuple[ShpeEvent, ...]: ...

    def list_upcoming_events(
        self,
        now: datetime,
        *,
        until: datetime | None = None,
        limit: int = 20,
    ) -> tuple[ShpeEvent, ...]: ...

    def create_task(self, task: ShpeTask) -> ShpeTask: ...

    def create_template_tasks(
        self, tasks: Iterable[ShpeTask]
    ) -> tuple[ShpeTask, ...]: ...

    def get_task(self, task_id: int) -> ShpeTask: ...

    def update_task(self, task: ShpeTask) -> ShpeTask: ...

    def list_tasks(self) -> tuple[ShpeTask, ...]: ...

    def list_outstanding_tasks(
        self,
        *,
        until: datetime | None = None,
        event_id: int | None = None,
        limit: int = 50,
    ) -> tuple[ShpeTask, ...]: ...

    def list_tasks_for_event(
        self, event_id: int, *, include_done: bool = False
    ) -> tuple[ShpeTask, ...]: ...

    def list_attached_tasks(self) -> tuple[ShpeTask, ...]: ...

    def list_standalone_tasks(self) -> tuple[ShpeTask, ...]: ...

    def create_contact(self, contact: ShpeContact) -> ShpeContact: ...

    def get_contact(self, contact_id: int) -> ShpeContact: ...

    def list_contacts(
        self, *, limit: int = 100, active_only: bool = True
    ) -> tuple[ShpeContact, ...]: ...


class SHPENotFoundError(LookupError):
    """Raised when a requested SHPE record does not exist."""


class UnknownChecklistTemplateError(ValueError):
    """Raised when a configured checklist template cannot be found."""


@dataclass(frozen=True, slots=True)
class ChecklistApplication:
    event: ShpeEvent
    template_name: str
    created_tasks: tuple[ShpeTask, ...]
    skipped_duplicates: int


@dataclass(frozen=True, slots=True)
class SHPEOverview:
    generated_at: datetime
    timezone_name: str
    upcoming_events: tuple[ShpeEvent, ...]
    outstanding_tasks: tuple[ShpeTask, ...]
    overdue_tasks: tuple[ShpeTask, ...]


@dataclass(frozen=True, slots=True)
class SHPEWeekView:
    generated_at: datetime
    ends_at: datetime
    timezone_name: str
    events: tuple[ShpeEvent, ...]
    overdue_tasks: tuple[ShpeTask, ...]
    attention_tasks: tuple[ShpeTask, ...]


class SHPEApplicationService:
    """Authorized, interface-neutral SHPE workflows over module-owned storage."""

    def __init__(
        self,
        repository: SHPERepositoryProtocol,
        authorization: OwnerAuthorizationPolicy,
        timezone_name: str,
        *,
        config: SHPEConfig | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.authorization = authorization
        self.timezone = ZoneInfo(timezone_name)
        self.timezone_name = timezone_name
        self.config = config or SHPEConfig({})
        self.clock = clock or (lambda: datetime.now(UTC))

    def current_time(self) -> datetime:
        """Return the configured clock in the Personal Ops timezone."""

        return self._now().astimezone(self.timezone)

    def create_event(
        self,
        actor: ActorContext,
        *,
        name: str,
        starts_at: datetime,
        ends_at: datetime,
        event_type: EventType | str = EventType.OTHER,
        status: EventStatus | str = EventStatus.PLANNING,
        location: str = "",
        description: str = "",
        notes: str = "",
        expected_attendance: int | None = None,
    ) -> ShpeEvent:
        self.authorization.require_mutation(actor)
        now = self._now()
        event = ShpeEvent(
            name=name,
            starts_at=starts_at,
            ends_at=ends_at,
            event_type=event_type,
            status=status,
            location=location,
            description=description,
            notes=notes,
            expected_attendance=expected_attendance,
            created_at=now,
            updated_at=now,
        )
        return self.repository.create_event(event)

    def get_event(self, actor: ActorContext, event_id: int) -> ShpeEvent:
        self.authorization.require_read(actor)
        return self._get_event(event_id)

    def update_event(
        self, actor: ActorContext, event_id: int, **changes: object
    ) -> ShpeEvent:
        self.authorization.require_mutation(actor)
        existing = self._get_event(event_id)
        allowed = {
            "name",
            "starts_at",
            "ends_at",
            "event_type",
            "status",
            "location",
            "description",
            "notes",
            "expected_attendance",
        }
        self._validate_changes(changes, allowed, "event")
        updated = replace(existing, **changes, updated_at=self._now())
        persisted = self.repository.update_event(updated)
        if persisted is None:
            raise SHPENotFoundError(f"SHPE event {event_id} was not found")
        return persisted

    def complete_event(self, actor: ActorContext, event_id: int) -> ShpeEvent:
        return self.update_event(actor, event_id, status=EventStatus.COMPLETED)

    def cancel_event(self, actor: ActorContext, event_id: int) -> ShpeEvent:
        return self.update_event(actor, event_id, status=EventStatus.CANCELLED)

    def list_events(self, actor: ActorContext) -> tuple[ShpeEvent, ...]:
        self.authorization.require_read(actor)
        return tuple(sorted(self.repository.list_events(), key=self._event_key))

    def list_upcoming_events(
        self,
        actor: ActorContext,
        *,
        days: int = 30,
        limit: int = 20,
    ) -> tuple[ShpeEvent, ...]:
        self.authorization.require_read(actor)
        days = self._positive_int(days, "days")
        limit = self._positive_int(limit, "limit")
        now = self._now()
        events = self.repository.list_upcoming_events(
            now, until=now + timedelta(days=days), limit=limit
        )
        return tuple(
            sorted(
                (event for event in events if event.status in _OPEN_EVENT_STATUSES),
                key=self._event_key,
            )
        )[:limit]

    def create_task(
        self,
        actor: ActorContext,
        *,
        title: str,
        description: str = "",
        event_id: int | None = None,
        owner: str = "",
        owner_contact_id: int | None = None,
        due_at: datetime | None = None,
        status: TaskStatus | str = TaskStatus.TODO,
        priority: TaskPriority | str = TaskPriority.NORMAL,
        notes: str = "",
    ) -> ShpeTask:
        self.authorization.require_mutation(actor)
        if event_id is not None:
            self._get_event(event_id)
        if owner_contact_id is not None:
            self._get_contact(owner_contact_id)
        now = self._now()
        task = ShpeTask(
            title=title,
            description=description,
            event_id=event_id,
            owner=owner,
            owner_contact_id=owner_contact_id,
            due_at=due_at,
            status=status,
            priority=priority,
            notes=notes,
            created_at=now,
            updated_at=now,
        )
        if task.status == TaskStatus.DONE:
            task = replace(task, completed_at=now)
        return self.repository.create_task(task)

    def get_task(self, actor: ActorContext, task_id: int) -> ShpeTask:
        self.authorization.require_read(actor)
        return self._get_task(task_id)

    def update_task(
        self, actor: ActorContext, task_id: int, **changes: object
    ) -> ShpeTask:
        self.authorization.require_mutation(actor)
        existing = self._get_task(task_id)
        allowed = {
            "title",
            "description",
            "event_id",
            "owner",
            "owner_contact_id",
            "due_at",
            "status",
            "priority",
            "notes",
        }
        self._validate_changes(changes, allowed, "task")
        if "event_id" in changes and changes["event_id"] is not None:
            self._get_event(self._positive_id(changes["event_id"], "event_id"))
        if "owner_contact_id" in changes and changes["owner_contact_id"] is not None:
            self._get_contact(
                self._positive_id(changes["owner_contact_id"], "owner_contact_id")
            )

        now = self._now()
        updated = replace(existing, **changes, updated_at=now)
        if updated.status == TaskStatus.DONE:
            updated = replace(updated, completed_at=existing.completed_at or now)
        elif existing.status == TaskStatus.DONE:
            updated = replace(updated, completed_at=None)
        persisted = self.repository.update_task(updated)
        if persisted is None:
            raise SHPENotFoundError(f"SHPE task {task_id} was not found")
        return persisted

    def complete_task(self, actor: ActorContext, task_id: int) -> ShpeTask:
        return self.update_task(actor, task_id, status=TaskStatus.DONE)

    def list_tasks(
        self, actor: ActorContext, *, include_closed: bool = False
    ) -> tuple[ShpeTask, ...]:
        self.authorization.require_read(actor)
        tasks = self.repository.list_tasks()
        if not include_closed:
            tasks = tuple(task for task in tasks if task.status in _OPEN_TASK_STATUSES)
        return tuple(sorted(tasks, key=self._task_key))

    def list_upcoming_tasks(
        self,
        actor: ActorContext,
        *,
        days: int = 7,
        limit: int = 50,
    ) -> tuple[ShpeTask, ...]:
        self.authorization.require_read(actor)
        days = self._positive_int(days, "days")
        limit = self._positive_int(limit, "limit")
        now = self._now()
        today = now.astimezone(self.timezone).date()
        last_day = today + timedelta(days=days)
        tasks = (
            task
            for task in self.repository.list_outstanding_tasks(limit=1000)
            if task.due_at is not None
            and today <= task.due_at.astimezone(self.timezone).date() <= last_day
        )
        return tuple(sorted(tasks, key=self._task_key))[:limit]

    def list_overdue_tasks(
        self, actor: ActorContext, *, limit: int = 50
    ) -> tuple[ShpeTask, ...]:
        self.authorization.require_read(actor)
        limit = self._positive_int(limit, "limit")
        today = self._now().astimezone(self.timezone).date()
        tasks = (
            task
            for task in self.repository.list_outstanding_tasks(limit=1000)
            if task.due_at is not None
            and task.due_at.astimezone(self.timezone).date() < today
        )
        return tuple(sorted(tasks, key=self._task_key))[:limit]

    def list_tasks_for_event(
        self,
        actor: ActorContext,
        event_id: int,
        *,
        include_done: bool = False,
    ) -> tuple[ShpeTask, ...]:
        self.authorization.require_read(actor)
        event_id = self._positive_id(event_id, "event_id")
        self._get_event(event_id)
        tasks = self.repository.list_tasks_for_event(event_id, include_done=include_done)
        return tuple(sorted(tasks, key=self._task_key))

    def list_attached_tasks(self, actor: ActorContext) -> tuple[ShpeTask, ...]:
        self.authorization.require_read(actor)
        return tuple(sorted(self.repository.list_attached_tasks(), key=self._task_key))

    def list_standalone_tasks(self, actor: ActorContext) -> tuple[ShpeTask, ...]:
        self.authorization.require_read(actor)
        return tuple(sorted(self.repository.list_standalone_tasks(), key=self._task_key))

    def apply_checklist_template(
        self, actor: ActorContext, event_id: int, template_name: str
    ) -> ChecklistApplication:
        self.authorization.require_mutation(actor)
        event = self._get_event(event_id)
        normalized_name = normalize_template_name(template_name)
        items = self.config.template(normalized_name)
        if items is None:
            raise UnknownChecklistTemplateError(
                f"Unknown SHPE checklist template: {template_name!r}"
            )

        now = self._now()
        tasks = tuple(
            ShpeTask(
                title=item.title,
                description=item.description,
                event_id=event.id,
                due_at=event.starts_at - timedelta(days=item.due_days_before),
                priority=item.priority,
                template_key=(
                    f"{normalized_name}:"
                    f"{'_'.join(item.title.casefold().replace('-', ' ').split())}"
                ),
                created_at=now,
                updated_at=now,
            )
            for item in items
        )
        created = tuple(self.repository.create_template_tasks(tasks))
        return ChecklistApplication(
            event=event,
            template_name=normalized_name,
            created_tasks=created,
            skipped_duplicates=len(tasks) - len(created),
        )

    def create_contact(
        self,
        actor: ActorContext,
        *,
        name: str,
        organization: str = "",
        category: ContactCategory | str = ContactCategory.OTHER,
        role: str = "",
        email: str = "",
        phone: str = "",
        notes: str = "",
    ) -> ShpeContact:
        self.authorization.require_mutation(actor)
        now = self._now()
        contact = ShpeContact(
            name=name,
            organization=organization,
            category=category,
            role=role,
            email=email,
            phone=phone,
            notes=notes,
            created_at=now,
            updated_at=now,
        )
        return self.repository.create_contact(contact)

    def list_contacts(
        self,
        actor: ActorContext,
        *,
        active_only: bool = True,
        limit: int = 100,
    ) -> tuple[ShpeContact, ...]:
        self.authorization.require_read(actor)
        limit = self._positive_int(limit, "limit")
        return tuple(
            self.repository.list_contacts(limit=limit, active_only=active_only)
        )

    def overview(
        self,
        actor: ActorContext,
        *,
        event_limit: int = 3,
        task_limit: int = 5,
    ) -> SHPEOverview:
        self.authorization.require_read(actor)
        event_limit = self._positive_int(event_limit, "event_limit")
        task_limit = self._positive_int(task_limit, "task_limit")
        now = self._now()
        today = now.astimezone(self.timezone).date()
        events = tuple(
            sorted(
                (
                    event
                    for event in self.repository.list_upcoming_events(
                        now, limit=event_limit
                    )
                    if event.status in _OPEN_EVENT_STATUSES
                ),
                key=self._event_key,
            )
        )[:event_limit]
        outstanding = tuple(
            sorted(self.repository.list_outstanding_tasks(limit=1000), key=self._task_key)
        )
        overdue = tuple(
            task
            for task in outstanding
            if task.due_at is not None
            and task.due_at.astimezone(self.timezone).date() < today
        )
        return SHPEOverview(
            generated_at=now.astimezone(self.timezone),
            timezone_name=self.timezone_name,
            upcoming_events=events,
            outstanding_tasks=outstanding[:task_limit],
            overdue_tasks=overdue,
        )

    def week(
        self,
        actor: ActorContext,
        *,
        days: int = 7,
        event_limit: int = 10,
        task_limit: int = 20,
    ) -> SHPEWeekView:
        self.authorization.require_read(actor)
        days = self._positive_int(days, "days")
        event_limit = self._positive_int(event_limit, "event_limit")
        task_limit = self._positive_int(task_limit, "task_limit")
        now = self._now()
        local_now = now.astimezone(self.timezone)
        today = local_now.date()
        last_day = today + timedelta(days=days)
        until = now + timedelta(days=days)
        events = tuple(
            sorted(
                (
                    event
                    for event in self.repository.list_upcoming_events(
                        now, until=until, limit=event_limit
                    )
                    if event.status in _OPEN_EVENT_STATUSES
                ),
                key=self._event_key,
            )
        )[:event_limit]
        outstanding = tuple(self.repository.list_outstanding_tasks(limit=1000))
        overdue = tuple(
            sorted(
                (
                    task
                    for task in outstanding
                    if task.due_at is not None
                    and task.due_at.astimezone(self.timezone).date() < today
                ),
                key=self._task_key,
            )
        )
        overdue_ids = {task.id for task in overdue}
        attention = tuple(
            sorted(
                (
                    task
                    for task in outstanding
                    if task.id not in overdue_ids
                    and (
                        task.priority in {TaskPriority.URGENT, TaskPriority.HIGH}
                        or (
                            task.due_at is not None
                            and today
                            <= task.due_at.astimezone(self.timezone).date()
                            <= last_day
                        )
                    )
                ),
                key=self._task_key,
            )
        )[:task_limit]
        return SHPEWeekView(
            generated_at=local_now,
            ends_at=until.astimezone(self.timezone),
            timezone_name=self.timezone_name,
            events=events,
            overdue_tasks=overdue[:task_limit],
            attention_tasks=attention,
        )

    def _get_event(self, event_id: object) -> ShpeEvent:
        event_id = self._positive_id(event_id, "event_id")
        try:
            event = self.repository.get_event(event_id)
        except KeyError as exc:
            raise SHPENotFoundError(f"SHPE event {event_id} was not found") from exc
        if event is None:
            raise SHPENotFoundError(f"SHPE event {event_id} was not found")
        return event

    def _get_task(self, task_id: object) -> ShpeTask:
        task_id = self._positive_id(task_id, "task_id")
        try:
            task = self.repository.get_task(task_id)
        except KeyError as exc:
            raise SHPENotFoundError(f"SHPE task {task_id} was not found") from exc
        if task is None:
            raise SHPENotFoundError(f"SHPE task {task_id} was not found")
        return task

    def _get_contact(self, contact_id: object) -> ShpeContact:
        contact_id = self._positive_id(contact_id, "contact_id")
        try:
            contact = self.repository.get_contact(contact_id)
        except KeyError as exc:
            raise SHPENotFoundError(f"SHPE contact {contact_id} was not found") from exc
        if contact is None:
            raise SHPENotFoundError(f"SHPE contact {contact_id} was not found")
        return contact

    def _now(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("SHPE clock must return a timezone-aware datetime")
        return value.astimezone(UTC)

    @staticmethod
    def _validate_changes(
        changes: dict[str, object], allowed: set[str], record_name: str
    ) -> None:
        if not changes:
            raise ValueError(f"At least one {record_name} field must be updated")
        unknown = sorted(set(changes) - allowed)
        if unknown:
            raise ValueError(
                f"Unsupported {record_name} update fields: {', '.join(unknown)}"
            )

    @staticmethod
    def _positive_id(value: object, field_name: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{field_name} must be a positive integer")
        return value

    @classmethod
    def _positive_int(cls, value: int, field_name: str) -> int:
        return cls._positive_id(value, field_name)

    @staticmethod
    def _event_key(event: ShpeEvent) -> tuple[datetime, int]:
        return event.starts_at, event.id or 0

    @staticmethod
    def _task_key(task: ShpeTask) -> tuple[int, datetime, str, int]:
        due = task.due_at or datetime.max.replace(tzinfo=UTC)
        return _PRIORITY_RANK[task.priority], due, task.title.casefold(), task.id or 0


__all__ = [
    "ChecklistApplication",
    "SHPEApplicationService",
    "SHPENotFoundError",
    "SHPEOverview",
    "SHPEWeekView",
    "UnknownChecklistTemplateError",
]
