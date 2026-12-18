from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from .modules import MorningContributor, MorningSection


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MorningReport:
    generated_at: datetime
    sections: tuple[MorningSection, ...]


class MorningAggregator:
    """Collect module sections independently and return a stable ordered report."""

    def __init__(
        self,
        contributors: Iterable[MorningContributor],
        timezone_name: str,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.contributors = tuple(contributors)
        self.timezone = ZoneInfo(timezone_name)
        self.clock = clock or (lambda: datetime.now(UTC))

    def build_report(self) -> MorningReport:
        ordered: list[tuple[int, int, MorningSection]] = []
        for index, contributor in enumerate(self.contributors):
            try:
                section = contributor.build_morning_section()
            except Exception:
                LOGGER.exception("Morning contributor failed: %s", contributor.name)
                section = MorningSection(
                    module=contributor.name,
                    title=contributor.title,
                    summary=f"{contributor.title} is temporarily unavailable.",
                    priority=contributor.priority,
                    status="unavailable",
                )
            if section is None or section.empty:
                continue
            ordered.append((section.priority, index, section))

        ordered.sort(key=lambda entry: (entry[0], entry[1]))
        generated_at = self.clock()
        if generated_at.tzinfo is None:
            generated_at = generated_at.replace(tzinfo=UTC)
        return MorningReport(
            generated_at=generated_at.astimezone(self.timezone),
            sections=tuple(section for _, _, section in ordered),
        )
