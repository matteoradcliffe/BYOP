from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.application.budget import BudgetMonth
from app.application.personal_todos import PersonalTodo
from app.core.time import local_day_bounds
from app.integrations.calendar import CalendarAuthorizationRequiredError, CalendarError
from app.web.calendar_view import calendar_url
from app.web.dependencies import dashboard_now, page_context, runtime, templates
from app.web.focus_activity import build_weekly_goal
from app.web.habit_activity import habit_week
from app.web.payday import payday_estimate
from app.web.routes.budget import _money
from app.web.security import require_csrf


router = APIRouter()
_WEEK = timedelta(days=7)
_DAY = timedelta(days=1)
_PRIORITY_FIELDS = ("priority_1", "priority_2", "priority_3")


@dataclass(frozen=True, slots=True)
class ReviewItem:
    title: str
    href: str
    when: datetime
    timed: bool = False
    detail: str = ""

    @property
    def date_label(self) -> str:
        label = f"{self.when:%a, %b} {self.when.day}"
        return f"{label} · {self.when.strftime('%I:%M %p').lstrip('0')}" if self.timed else label


@dataclass(frozen=True, slots=True)
class SpendingMonth:
    month: str
    label: str
    weekly_spent: int
    limited_spent: int
    monthly_limit: int | None


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _task_link(todo_id: str) -> str:
    return f"/priorities#todo-{todo_id}"


def _task_activity(todos: tuple[PersonalTodo, ...], now: datetime, week: date, upcoming_end: date):
    zone = now.tzinfo
    now_utc = now.astimezone(UTC)
    completed, overdue, upcoming = [], [], []
    for item in todos:
        href = _task_link(item.todo_id)
        if item.completed:
            if item.completed_at:
                when = datetime.fromisoformat(item.completed_at).astimezone(zone)
                if week <= when.date() and when.astimezone(UTC) <= now_utc:
                    completed.append(ReviewItem(item.title, href, when))
        elif item.due_at:
            when = datetime.fromisoformat(item.due_at).replace(tzinfo=zone)
            timed = bool(item.due_time_input)
            if when.date() < now.date() or (timed and when.astimezone(UTC) < now_utc):
                overdue.append(ReviewItem(item.title, href, when, timed))
            elif when.date() < upcoming_end:
                upcoming.append(ReviewItem(item.title, href, when, timed, "To-do"))
    return completed, overdue, upcoming


def _calendar_activity(request: Request, now: datetime, end: date) -> tuple[list[ReviewItem], str]:
    dashboard = runtime(request)
    service = dashboard.commands.calendar_service
    if dashboard.settings.offline:
        return [], "Calendar is unavailable in offline mode."
    if service is None:
        return [], "Calendar has not been set up."
    try:
        events = service.events_between(dashboard.actor, now, local_day_bounds(end, now.tzinfo)[0])
    except CalendarAuthorizationRequiredError:
        return [], "Google Calendar needs to be reconnected."
    except CalendarError:
        return [], "Calendar is temporarily unavailable."

    items = []
    for event in events:
        if event.starts_at is not None:
            when = event.starts_at.astimezone(now.tzinfo)
        else:
            when = local_day_bounds(event.start_date, now.tzinfo)[0].astimezone(now.tzinfo)
        link = calendar_url("day", max(now.date(), when.date()))
        detail = f"Calendar · {event.calendar_name}" if event.calendar_name else "Calendar"
        items.append(ReviewItem(event.title, link, when, not event.all_day, detail))
    return items, ""


def _months(start: date, end: date) -> tuple[str, ...]:
    return tuple(dict.fromkeys((start.strftime("%Y-%m"), (end - _DAY).strftime("%Y-%m"))))


def _spending(month: str, budget: BudgetMonth, week: date, today: date) -> SpendingMonth:
    limited_categories = {
        category.id: category.limit_cents for category in budget.categories if category.limit_cents is not None
    }
    week_start, today_iso = week.isoformat(), today.isoformat()
    expenses = tuple(
        item for item in budget.transactions if item.kind == "expense" and item.entry_date <= today_iso
    )
    return SpendingMonth(
        month,
        date.fromisoformat(f"{month}-01").strftime("%B %Y"),
        sum(item.amount_cents for item in expenses if item.entry_date >= week_start),
        sum(item.amount_cents for item in expenses if item.category_id in limited_categories),
        sum(limited_categories.values()) if limited_categories else None,
    )


def _budget_activity(request: Request, now: datetime, week: date, upcoming_end: date):
    today = now.date()
    review_months = _months(week, today + _DAY)
    upcoming_months = _months(today, upcoming_end)
    store = request.app.state.budget_store
    months = {month: store.month_view(month) for month in dict.fromkeys((*review_months, *upcoming_months))}
    spending = [_spending(month, months[month], week, today) for month in review_months]
    bills = []
    for month in upcoming_months:
        for bill in months[month].bills:
            due = date.fromisoformat(bill.due_date)
            if bill.paid_on is None and today <= due < upcoming_end:
                when = local_day_bounds(due, now.tzinfo)[0].astimezone(now.tzinfo)
                bills.append(ReviewItem(
                    bill.title, f"/budget?month={month}#budget-bill-{bill.id}", when,
                    detail=f"Bill · {_money(bill.amount_cents)}",
                ))
    return spending, bills


def _focus_activity(request: Request, now: datetime, week: date) -> list[tuple[str, int]]:
    dashboard = runtime(request)
    history = request.app.state.focus_history
    totals = history.class_minutes_between(local_day_bounds(week, now.tzinfo)[0], now)
    school = dashboard.commands.school_service
    courses = school.list_courses(dashboard.actor, active_only=None) if school is not None and totals else ()
    course_titles = {course.id: f"{course.code} · {course.name} ({course.term})" for course in courses}
    local_titles = {item.id: item.title for item in history.classes()} if totals else {}
    rows = []
    for (course_id, class_id), minutes in totals.items():
        if class_id is not None:
            label = local_titles.get(class_id, "Focus class")
        elif course_id is not None:
            label = course_titles.get(course_id, f"Unavailable class #{course_id}")
        else:
            label = "Unassigned"
        rows.append((label, minutes))
    return sorted(rows, key=lambda row: (-row[1], row[0].casefold()))


def _focus_context(request: Request, now: datetime) -> dict[str, object]:
    focus = _focus_activity(request, now, _monday(now.date()))
    minutes = sum(value for _, value in focus)
    return {
        "focus": focus,
        "focus_minutes": minutes,
        "focus_goal": build_weekly_goal(request.app.state.focus_history, now, week_minutes=minutes),
    }


@router.get("/weekly-review/focus")
def weekly_focus(request: Request) -> dict[str, object]:
    return _focus_context(request, dashboard_now(request))


def _date_range(first: date, last: date) -> str:
    start = f"{first:%b} {first.day}"
    if first.year != last.year:
        start += f", {first.year}"
    return f"{start} – {last:%b} {last.day}, {last.year}"


@router.get("/weekly-review")
def weekly_review(request: Request):
    now = dashboard_now(request)
    week = _monday(now.date())
    next_week = week + _WEEK
    upcoming_end = now.date() + _WEEK
    state = request.app.state
    todos = state.personal_todos.list()
    tasks = {item.todo_id: item for item in todos}
    open_tasks = {item.todo_id: item for item in todos if not item.completed}
    completed, overdue, upcoming = _task_activity(todos, now, week, upcoming_end)
    calendar, calendar_notice = _calendar_activity(request, now, upcoming_end)
    spending, bills = _budget_activity(request, now, week, upcoming_end)
    profile = state.profile_store
    selected = tuple(key for key in profile.read_weekly_priorities(next_week) if key in open_tasks)
    this_week_priorities = tuple(tasks[key] for key in profile.read_weekly_priorities(week) if key in tasks)
    return templates(request).TemplateResponse(
        request=request,
        name="weekly_review.html",
        context=page_context(
            request,
            page_title="Weekly Review",
            current_week_label=_date_range(week, next_week - _DAY),
            next_week_label=_date_range(next_week, next_week + _WEEK - _DAY),
            next_week=next_week,
            upcoming_label=_date_range(now.date(), upcoming_end - _DAY),
            completed=sorted(completed, key=lambda item: item.when.astimezone(UTC), reverse=True),
            overdue=sorted(overdue, key=lambda item: item.when.astimezone(UTC)),
            upcoming=sorted((*upcoming, *calendar, *bills), key=lambda item: item.when.astimezone(UTC)),
            calendar_notice=calendar_notice,
            spending=spending,
            weekly_spent=sum(row.weekly_spent for row in spending),
            **_focus_context(request, now),
            habits=habit_week(state.habit_store.list(), now.date()),
            open_tasks=open_tasks.values(),
            this_week_priorities=this_week_priorities,
            selected=selected,
            priority_fields=_PRIORITY_FIELDS,
            money=_money,
            payday=payday_estimate(state.budget_store, now.date()),
        ),
    )


def _save_priorities(request: Request, week_of: str, selected: tuple[str, ...]) -> None:
    next_week = _monday(dashboard_now(request).date()) + _WEEK
    if week_of != next_week.isoformat():
        raise HTTPException(400, "The review week has changed. Open Weekly Review again and save your choices.")
    open_ids = {item.todo_id for item in request.app.state.personal_todos.list() if not item.completed}
    if len(selected) != len(set(selected)) or not open_ids.issuperset(selected):
        raise HTTPException(400, "Choose a different open to-do for each priority.")
    request.app.state.profile_store.save_weekly_priorities(next_week, selected)


@router.post("/weekly-review")
async def save_weekly_review(request: Request):
    async with request.form(max_files=0, max_fields=5) as form:
        require_csrf(request, form.get("csrf_token"))
        week_of = str(form.get("week_of", ""))
        values = tuple(str(form.get(key, "")) for key in _PRIORITY_FIELDS)
    await run_in_threadpool(_save_priorities, request, week_of, tuple(value for value in values if value))
    return RedirectResponse("/weekly-review?message=Next+week%27s+priorities+saved.", status_code=303)
