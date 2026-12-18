from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.core.config import PROJECT_ROOT, load_yaml


@dataclass(frozen=True, slots=True)
class CareerConfig:
    stale_application_days: int
    follow_up_due_soon_days: int
    interview_urgent_hours: int
    opportunity_deadline_warning_days: int
    priority_limit: int
    max_displayed_applications: int
    morning_max_items: int

    def __post_init__(self) -> None:
        bounds = {
            "stale_application_days": (1, 365),
            "follow_up_due_soon_days": (1, 90),
            "interview_urgent_hours": (1, 24 * 14),
            "opportunity_deadline_warning_days": (1, 180),
            "priority_limit": (1, 20),
            "max_displayed_applications": (1, 50),
            "morning_max_items": (1, 10),
        }
        for field_name, (minimum, maximum) in bounds.items():
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{field_name} must be an integer")
            if not minimum <= value <= maximum:
                raise ValueError(
                    f"{field_name} must be from {minimum} to {maximum}"
                )


def load_career_config(path: Path | None = None) -> CareerConfig:
    raw = load_yaml(path or PROJECT_ROOT / "config" / "career.yaml")
    career = raw.get("career")
    if not isinstance(career, dict):
        raise ValueError("The 'career' configuration section must be a mapping")
    return CareerConfig(
        stale_application_days=career.get("stale_application_days"),
        follow_up_due_soon_days=career.get("follow_up_due_soon_days"),
        interview_urgent_hours=career.get("interview_urgent_hours"),
        opportunity_deadline_warning_days=career.get(
            "opportunity_deadline_warning_days"
        ),
        priority_limit=career.get("priority_limit"),
        max_displayed_applications=career.get("max_displayed_applications"),
        morning_max_items=career.get("morning_max_items"),
    )


__all__ = ["CareerConfig", "load_career_config"]
