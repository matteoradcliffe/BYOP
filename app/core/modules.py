from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .commands import DiscordCommandRegistrar


@dataclass(frozen=True, slots=True)
class MorningItem:
    """One interface-neutral item within a module's morning section."""

    title: str
    detail: str = ""
    url: str = ""

    @property
    def empty(self) -> bool:
        return not (self.title.strip() or self.detail.strip() or self.url.strip())


@dataclass(frozen=True, slots=True)
class MorningSection:
    """One module's contribution to the daily command center."""

    module: str
    title: str
    items: tuple[MorningItem, ...] = ()
    summary: str = ""
    priority: int = 100
    status: str = "ok"

    @property
    def empty(self) -> bool:
        return not self.summary.strip() and not any(
            not item.empty for item in self.items
        )


class MorningContributor(Protocol):
    name: str
    title: str
    priority: int

    def build_morning_section(self) -> MorningSection | None: ...


class PersonalOpsModule(Protocol):
    name: str

    def register_discord_commands(self, registrar: DiscordCommandRegistrar) -> None: ...
