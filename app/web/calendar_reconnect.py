"""Owner-only Google Calendar grant checks for the running dashboard."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

from app.application.voice_diary import private_data_directory
from app.integrations.calendar import (
    CalendarAuthorizationRequiredError,
    CalendarConfigurationError,
    CalendarError,
)
from app.integrations.calendar.google import GoogleCalendarReader
from app.integrations.calendar.google_write import (
    GOOGLE_CALENDAR_WRITE_TOKEN_NAME,
    GoogleCalendarWriter,
)
from app.web.runtime import DashboardRuntime


LOGGER = logging.getLogger(__name__)
CHECK_INTERVAL_SECONDS = 600


@dataclass(frozen=True, slots=True)
class CalendarGrantProbe:
    grant_file: Path
    read: Callable[[], None]


class CalendarReconnectMonitor:
    def __init__(
        self, path: Path, probes: dict[str, CalendarGrantProbe], *, standard_windows_config: bool = False,
    ) -> None:
        self._path = path
        self._probes = probes
        self._state, self._incidents = self._load()
        self._saved = (self._state, self._incidents)
        self.verified: tuple[str, ...] = ()
        self.standard_windows_config = standard_windows_config

    @property
    def reconnect(self) -> tuple[str, ...]:
        return tuple(name for name, status in self._state.items() if status == "reconnect")

    def _load(self) -> tuple[dict[str, str], dict[str, str]]:
        try:
            saved = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}, {}
        if not isinstance(saved, dict):
            return {}, {}
        state = {
            name: saved[name]
            for name in self._probes
            if saved.get(name) in ("verified", "reconnect")
        }
        incidents = saved.get("incidents")
        if not isinstance(incidents, dict):
            return state, {}
        return state, {
            name: incident
            for name, incident in incidents.items()
            if state.get(name) == "reconnect" and isinstance(incident, str)
            and re.fullmatch(r"[a-f0-9]{32}", incident)
        }

    def _save(self) -> None:
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(dir=self._path.parent, prefix=".calendar-connection-", suffix=".tmp")
        staged = Path(name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                snapshot: dict[str, object] = dict(self._state)
                if self._incidents:
                    snapshot["incidents"] = self._incidents
                json.dump(snapshot, stream)
            os.replace(staged, self._path)
        finally:
            staged.unlink(missing_ok=True)

    def check(self) -> None:
        state = self._state.copy()
        verified = []
        for name, probe in self._probes.items():
            if name not in state and not probe.grant_file.is_file():
                continue
            try:
                probe.read()
            except CalendarAuthorizationRequiredError:
                state[name] = "reconnect"
            except CalendarConfigurationError:
                state.pop(name, None)
            except CalendarError:
                continue
            else:
                state[name] = "verified"
                verified.append(name)
        self._state = state
        self._incidents = {
            name: self._incidents.get(name) or uuid4().hex
            for name, status in state.items() if status == "reconnect"
        }
        self.verified = tuple(verified)
        snapshot = (self._state, self._incidents)
        if snapshot != self._saved:
            try:
                self._save()
            except OSError as error:
                LOGGER.warning("Calendar connection status could not be saved (%s).", type(error).__name__)
            else:
                self._saved = snapshot

    async def worker(self, interval_seconds: float = CHECK_INTERVAL_SECONDS) -> None:
        while True:
            try:
                await asyncio.to_thread(self.check)
            except Exception as error:
                LOGGER.warning("Calendar connection check could not complete (%s).", type(error).__name__)
            await asyncio.sleep(interval_seconds)


def calendar_reconnect_monitor(
    runtime: DashboardRuntime, writer: GoogleCalendarWriter | None,
) -> CalendarReconnectMonitor | None:
    settings = runtime.settings
    if (
        runtime.sample_mode or settings.offline
        or not settings.module_enabled("calendar") or settings.calendar_provider != "google"
    ):
        return None
    reader = getattr(runtime.commands.calendar_service, "reader", None)
    if not isinstance(reader, GoogleCalendarReader):
        return None
    probe_reader = GoogleCalendarReader(
        reader.authenticator, settings.timezone, session_factory=reader.session_factory,
        max_retries=0, request_timeout_seconds=12,
    )
    read_grant = settings.google_calendar_token_path
    probes = {"read": CalendarGrantProbe(read_grant, probe_reader.probe_access)}
    if writer is not None:
        edit_grant = read_grant.with_name(GOOGLE_CALENDAR_WRITE_TOKEN_NAME)
        probes["edit"] = CalendarGrantProbe(edit_grant, writer.probe_access)
    local_app_data = os.getenv("LOCALAPPDATA")
    settings_file = os.getenv("PERSONAL_OPS_ENV_FILE")
    standard_windows_config = bool(
        os.name == "nt" and local_app_data and settings_file
        and Path(settings_file) == Path(local_app_data) / "PersonalOps" / ".env"
    )
    return CalendarReconnectMonitor(
        private_data_directory() / "calendar-connection.json", probes,
        standard_windows_config=standard_windows_config,
    )
