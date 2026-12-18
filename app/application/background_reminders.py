"""Send actionable private reminders from the supervised Discord bot."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
from uuid import uuid4
from zoneinfo import ZoneInfo

import discord

from app.application.budget import BudgetStore, private_budget_path
from app.application.profile import private_profile_path
from app.application.voice_diary import private_data_directory
from app.integrations.calendar.google import GoogleCalendarReader


LOGGER = logging.getLogger(__name__)
_CHECK_SECONDS = 60
_LEASE_SECONDS = 120
_RETRY_SECONDS = 300
_REQUEST_TIMEOUT = 20
_BILL_KIND = "due_bills"
_CALENDAR_KIND = "calendar_reconnect"


@dataclass(frozen=True, slots=True)
class BackgroundReminderSettings:
    due_bills: bool = True
    calendar_reconnect: bool = True


@dataclass(frozen=True, slots=True)
class _Claim:
    token: str
    keys: tuple[str, ...]


_SETTINGS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS owner_background_reminders (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        due_bills INTEGER NOT NULL CHECK (due_bills IN (0, 1)),
        calendar_reconnect INTEGER NOT NULL CHECK (calendar_reconnect IN (0, 1))
    )
"""
_RECEIPTS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS owner_background_reminder_receipts (
        kind TEXT NOT NULL,
        reminder_key TEXT NOT NULL,
        claim_token TEXT NOT NULL,
        next_attempt REAL NOT NULL,
        sent_at REAL,
        PRIMARY KEY (kind, reminder_key)
    )
"""


class BackgroundReminderStore:
    """Keep background reminder preferences and delivery receipts in the private profile database."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _write(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection

    @staticmethod
    def _has_table(connection: sqlite3.Connection, table: str) -> bool:
        return connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?", (table,)
        ).fetchone() is not None

    @classmethod
    def _settings(cls, connection: sqlite3.Connection) -> BackgroundReminderSettings:
        if cls._has_table(connection, "owner_background_reminders"):
            row = connection.execute(
                "SELECT due_bills, calendar_reconnect FROM owner_background_reminders WHERE id = 1"
            ).fetchone()
            if row is not None:
                return BackgroundReminderSettings(bool(row[0]), bool(row[1]))
        return BackgroundReminderSettings()

    def get_settings(self) -> BackgroundReminderSettings:
        if not self.path.is_file():
            return BackgroundReminderSettings()
        database_uri = f"{self.path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(database_uri, uri=True)) as connection:
            return self._settings(connection)

    def save_settings(self, due_bills: bool, calendar_reconnect: bool) -> None:
        with self._write() as connection:
            connection.execute(_SETTINGS_SCHEMA)
            connection.execute(
                """
                INSERT INTO owner_background_reminders VALUES (1, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    due_bills = excluded.due_bills, calendar_reconnect = excluded.calendar_reconnect
                """,
                (due_bills, calendar_reconnect),
            )

    def last_sent_at(self, kind: str) -> datetime | None:
        if not self.path.is_file():
            return None
        database_uri = f"{self.path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(database_uri, uri=True)) as connection:
            if not self._has_table(connection, "owner_background_reminder_receipts"):
                return None
            timestamp, = connection.execute(
                "SELECT MAX(sent_at) FROM owner_background_reminder_receipts WHERE kind = ?", (kind,)
            ).fetchone()
        return datetime.fromtimestamp(timestamp, UTC) if timestamp is not None else None

    def claim(self, kind: str, keys: Iterable[str], now: datetime) -> _Claim:
        keys = tuple(dict.fromkeys(keys))
        token = uuid4().hex
        claimed = []
        if keys:
            with self._write() as connection:
                if getattr(self._settings(connection), kind):
                    connection.execute(_RECEIPTS_SCHEMA)
                    timestamp = now.timestamp()
                    for key in keys:
                        cursor = connection.execute(
                            """
                            INSERT INTO owner_background_reminder_receipts
                                (kind, reminder_key, claim_token, next_attempt) VALUES (?, ?, ?, ?)
                            ON CONFLICT (kind, reminder_key) DO UPDATE SET
                                claim_token = excluded.claim_token, next_attempt = excluded.next_attempt
                            WHERE sent_at IS NULL AND next_attempt <= ?
                            """,
                            (kind, key, token, timestamp + _LEASE_SECONDS, timestamp),
                        )
                        if cursor.rowcount:
                            claimed.append(key)
        return _Claim(token, tuple(claimed))

    def finish(self, claim: _Claim, now: datetime, *, sent: tuple[str, ...] = (), retry: bool = False) -> None:
        timestamp = now.timestamp()
        confirmed = set(sent)
        next_attempt = timestamp + _RETRY_SECONDS if retry else timestamp
        with self._write() as connection:
            connection.executemany(
                """
                UPDATE owner_background_reminder_receipts
                SET sent_at = ?, next_attempt = ?, claim_token = ''
                WHERE reminder_key = ? AND claim_token = ?
                """,
                ((timestamp if key in confirmed else None, next_attempt, key, claim.token) for key in claim.keys),
            )


def _bills_due_soon(budget: BudgetStore, now: datetime) -> tuple[str, ...]:
    if now.hour < 9 or not budget.path.is_file():
        return ()
    today = now.date()
    tomorrow = today + timedelta(days=1)
    due_dates = {today.isoformat(), tomorrow.isoformat()}
    months = sorted({due_date[:7] for due_date in due_dates})
    return tuple(
        f"{bill.id}:{month}"
        for month in months
        for bill in budget.month_view(month).bills
        if bill.paid_on is None and bill.due_date in due_dates
    )


def _calendar_faults(status_path: Path | None) -> tuple[str, ...]:
    if status_path is None:
        return ()
    try:
        document = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    if not isinstance(document, dict) or not isinstance(incidents := document.get("incidents"), dict):
        return ()
    return tuple(
        f"{grant}:{incident}"
        for grant in ("read", "edit")
        if document.get(grant) == "reconnect" and isinstance(incident := incidents.get(grant), str)
        and re.fullmatch(r"[a-f0-9]{32}", incident)
    )


def _message(kind: str, count: int) -> str:
    if kind == _BILL_KIND:
        summary = "An unpaid bill is due today or tomorrow" if count == 1 else f"{count} unpaid bills are due today or tomorrow"
        return f"Personal Ops reminder\n{summary}. Open Budget for details."
    return "Personal Ops reminder\nGoogle Calendar needs to reconnect. Open System → Calendar connection for the steps."


async def _deliver_group(
    client, store: BackgroundReminderStore, owner_id: int, kind: str, candidates: Callable[[], tuple[str, ...]],
    now: datetime,
) -> None:
    if not getattr(await asyncio.to_thread(store.get_settings), kind):
        return
    claim = await asyncio.to_thread(store.claim, kind, await asyncio.to_thread(candidates), now)
    if not claim.keys:
        return
    try:
        user = await asyncio.wait_for(client.fetch_user(owner_id), timeout=_REQUEST_TIMEOUT)
        still_due = set(await asyncio.to_thread(candidates))
        keys = tuple(key for key in claim.keys if key in still_due)
        if not keys or not getattr(await asyncio.to_thread(store.get_settings), kind):
            await asyncio.to_thread(store.finish, claim, now)
            return
        identity = "\n".join((str(owner_id), kind, *sorted(keys)))
        nonce = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        await asyncio.wait_for(
            user.send(_message(kind, len(keys)), allowed_mentions=discord.AllowedMentions.none(), nonce=nonce),
            timeout=_REQUEST_TIMEOUT,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        await asyncio.to_thread(store.finish, claim, now, retry=True)
        LOGGER.warning("Background Discord reminder failed; will retry (%s)", type(exc).__name__)
    else:
        await asyncio.to_thread(store.finish, claim, now, sent=keys)


async def deliver_background_reminders_once(
    client, store: BackgroundReminderStore, budget: BudgetStore, calendar_status_path: Path | None,
    owner_user_id: str, now: datetime,
) -> None:
    try:
        owner_id = int(owner_user_id)
    except (ValueError, TypeError):
        return
    if owner_id <= 0:
        return
    groups = (
        (_BILL_KIND, lambda: _bills_due_soon(budget, now)),
        (_CALENDAR_KIND, lambda: _calendar_faults(calendar_status_path)),
    )
    for kind, candidates in groups:
        try:
            await _deliver_group(client, store, owner_id, kind, candidates, now)
        except (sqlite3.Error, OSError) as exc:
            LOGGER.warning("Background Discord reminder state is unavailable (%s)", type(exc).__name__)


async def run_background_reminder_worker(client, service, owner_user_id: str) -> None:
    if not owner_user_id:
        return
    store = BackgroundReminderStore(private_profile_path())
    budget = BudgetStore(private_budget_path())
    timezone = ZoneInfo(service.briefing_timezone)
    calendar_reader = getattr(getattr(service, "calendar_service", None), "reader", None)
    calendar_status_path = None
    if "calendar" in service.enabled_modules and isinstance(calendar_reader, GoogleCalendarReader):
        calendar_status_path = private_data_directory() / "calendar-connection.json"
    await client.wait_until_ready()
    LOGGER.info("Background Discord reminder worker started")
    while True:
        try:
            await deliver_background_reminders_once(
                client, store, budget, calendar_status_path, owner_user_id, datetime.now(timezone),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.warning("Background Discord reminder worker failed (%s)", type(exc).__name__)
        await asyncio.sleep(_CHECK_SECONDS)
