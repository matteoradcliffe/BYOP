from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Request

from app.application.personal_analytics import AnalyticsDay, AnalyticsPeriod, build_analytics
from app.application.voice_diary import MOOD_OPTIONS
from app.web.dependencies import dashboard_now, page_context, templates
from app.web.routes.budget import _money


router = APIRouter()


@dataclass(frozen=True, slots=True)
class Metric:
    key: str
    label: str

    def value(self, row: AnalyticsPeriod | AnalyticsDay) -> int:
        if self.key == "moods":
            return sum(count for _, count in row.moods)
        if self.key == "spending":
            return row.spent_cents
        return row.focus_minutes if self.key == "focus" else row.tasks

    def display(self, row: AnalyticsPeriod | AnalyticsDay) -> str:
        value = self.value(row)
        if self.key == "spending":
            return _money(value)
        return f"{value} min" if self.key == "focus" else str(value)


METRICS = (
    Metric("focus", "Focus time"), Metric("tasks", "To-dos completed"),
    Metric("spending", "Spending"), Metric("moods", "Diary moods"),
)


@router.get("/analytics")
def analytics_page(request: Request, days: int = 7, metric: str = "focus"):
    selected = next((item for item in METRICS if item.key == metric), None)
    if selected is None or days not in (7, 28):
        raise ValueError("Choose a listed metric and a 7- or 28-day period.")
    state = request.app.state
    summary = build_analytics(
        now=dashboard_now(request), days=days, history=state.focus_history,
        todos=state.personal_todos.list(), budget=state.budget_store, diary=state.voice_diary,
    )
    current, previous = summary.current, summary.previous
    maximum = max(selected.value(day) for day in (*current.days, *previous.days))
    return templates(request).TemplateResponse(
        request=request, name="analytics.html", context=page_context(
            request, page_title="Personal Analytics", days=days, current=current, previous=previous,
            pairs=tuple(zip(reversed(current.days), reversed(previous.days))),
            metrics=METRICS, selected=selected, maximum=maximum, mood_names=dict(MOOD_OPTIONS),
            current_moods=dict(current.moods), previous_moods=dict(previous.moods), money=_money,
        ),
    )
