from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from collections.abc import Sequence

from app.core.actors import ActorContext
from app.integrations.calendar import CalendarEvent
from app.modules.career.models import CareerInterview, InterviewStatus
from app.modules.career.service import CareerInterviewView

from .calendar import (
    CalendarApplicationService,
    calendar_event_bounds,
    intervals_overlap,
)


@dataclass(frozen=True, slots=True)
class CareerInterviewConflict:
    """One Career interview and its overlapping read-only Calendar events."""

    interview_view: CareerInterviewView
    calendar_events: tuple[CalendarEvent, ...]

    def __post_init__(self) -> None:
        if not self.calendar_events:
            raise ValueError("an interview conflict requires at least one Calendar event")

    @property
    def interview(self) -> CareerInterview:
        return self.interview_view.interview


class CareerCalendarConflictEnricher:
    """Compare known Career interview intervals with one bounded Calendar read."""

    def __init__(self, calendar_service: CalendarApplicationService) -> None:
        self.calendar_service = calendar_service

    def conflicts_for_interviews(
        self,
        actor: ActorContext,
        interviews: Sequence[CareerInterviewView],
    ) -> tuple[CareerInterviewConflict, ...]:
        eligible = tuple(
            view
            for view in interviews
            if view.interview.status is InterviewStatus.SCHEDULED
            and view.interview.duration_minutes is not None
        )
        if not eligible:
            return ()

        windows = tuple(
            (
                view,
                view.interview.scheduled_at,
                view.interview.scheduled_at
                + timedelta(minutes=view.interview.duration_minutes or 0),
            )
            for view in eligible
        )
        query_start = min(start for _, start, _ in windows)
        query_end = max(end for _, _, end in windows)
        calendar_events = self.calendar_service.events_between(
            actor,
            query_start,
            query_end,
        )
        if not calendar_events:
            return ()

        calendar_windows = tuple(
            (
                event,
                *calendar_event_bounds(event, self.calendar_service.timezone),
            )
            for event in calendar_events
        )
        conflicts: list[CareerInterviewConflict] = []
        for view, interview_start, interview_end in windows:
            matches = tuple(
                event
                for event, event_start, event_end in calendar_windows
                if intervals_overlap(
                    interview_start,
                    interview_end,
                    event_start,
                    event_end,
                )
            )
            if matches:
                conflicts.append(CareerInterviewConflict(view, matches))
        return tuple(conflicts)


__all__ = ["CareerCalendarConflictEnricher", "CareerInterviewConflict"]
