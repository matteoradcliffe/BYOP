from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from app.application.commands import PersonalOpsCommandService
from app.core.actors import ActorContext
from app.core.config import AppSettings


@dataclass(slots=True)
class DashboardRuntime:
    commands: PersonalOpsCommandService
    settings: AppSettings
    sample_mode: bool = False
    temporary_directory: TemporaryDirectory[str] | None = field(default=None, repr=False)

    @property
    def actor(self) -> ActorContext:
        return ActorContext.local_cli()

    @property
    def enabled_modules(self) -> frozenset[str]:
        return self.commands.enabled_modules

    @property
    def database_label(self) -> str:
        path = Path(self.settings.database_path)
        return path.name if not self.sample_mode else f"temporary/{path.name}"

    def close(self) -> None:
        if self.temporary_directory is not None:
            self.temporary_directory.cleanup()
            self.temporary_directory = None


__all__ = ["DashboardRuntime"]
