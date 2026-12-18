from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, tzinfo
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from app.core.config import configured_data_root


MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_TRANSCRIPT_LENGTH = 10_000
AUDIO_MEDIA_TYPES = frozenset({"audio/webm", "audio/mp4", "audio/ogg"})
MOOD_OPTIONS = (
    ("🥳", "Excited"),
    ("😊", "Happy"),
    ("😌", "Calm"),
    ("😐", "Okay"),
    ("😔", "Sad"),
    ("😤", "Frustrated"),
    ("😴", "Tired"),
    ("😰", "Anxious"),
)


def private_data_directory() -> Path:
    restored_root = configured_data_root()
    if restored_root is not None:
        return restored_root / "private"
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        data_root = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    else:
        data_root = Path.home() / ".local" / "share"
    # An existing installation can have a named app directory beside its .env file.
    settings = os.environ.get("PERSONAL_OPS_ENV_FILE")
    if settings and os.name == "nt":
        path = Path(settings)
        if (path.name == ".env" and path.parent.parent == data_root
                and path.parent.name.casefold().endswith("personalops")):
            return path.parent
    return data_root / "PersonalOps"


def private_diary_path() -> Path:
    return private_data_directory() / "diary" / "voice-diary.sqlite3"


class DiaryConflict(ValueError):
    """The client is retrying a different recording or editing an out-of-date entry."""


def _revision(entry_id: int, transcript: str, mood: str) -> str:
    return sha256(json.dumps([entry_id, transcript, mood]).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class DiaryEntry:
    id: int
    created_at: str
    created_label: str
    transcript: str
    mood: str

    @property
    def revision(self) -> str:
        return _revision(self.id, self.transcript, self.mood)


class VoiceDiary:
    """Store entries and recordings together in a dedicated private database."""

    def __init__(self, path: Path, timezone_name: str) -> None:
        self.path = path
        self.timezone = ZoneInfo(timezone_name)

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS diary_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    transcript TEXT NOT NULL DEFAULT '',
                    mood TEXT NOT NULL DEFAULT '',
                    media_type TEXT NOT NULL,
                    audio BLOB NOT NULL,
                    recording_key TEXT UNIQUE
                )
                """
            )
            yield connection

    def list_entries(self) -> tuple[DiaryEntry, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, created_at, transcript, mood FROM diary_entries ORDER BY id DESC"
            ).fetchall()

        entries = []
        for entry_id, created_at, transcript, mood in rows:
            local = datetime.fromisoformat(created_at).astimezone(self.timezone)
            clock = local.strftime("%I:%M %p").lstrip("0")
            label = f"{local:%a, %b} {local.day}, {local.year} at {clock}"
            entries.append(DiaryEntry(entry_id, created_at, label, transcript, mood))
        return tuple(entries)

    def record(self, media_type: str, audio: bytes, recording_key: str | None = None) -> int:
        if len(audio) > MAX_AUDIO_BYTES:
            raise ValueError("The recording exceeds the 10 MB limit.")
        if not _matches_recording_format(media_type, audio):
            raise ValueError("The recording is empty or does not match its audio format.")
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO diary_entries (created_at, media_type, audio, recording_key)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (recording_key) DO NOTHING
                """,
                (datetime.now(UTC).isoformat(), media_type, audio, recording_key),
            )
            if cursor.rowcount:
                return cursor.lastrowid
            entry_id, identical = connection.execute(
                "SELECT id, media_type = ? AND audio = ? FROM diary_entries WHERE recording_key = ?",
                (media_type, audio, recording_key),
            ).fetchone()
            if not identical:
                raise DiaryConflict("A different memo already uses this recording ID.")
            return entry_id

    def read_audio(self, entry_id: int) -> tuple[str, bytes]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT media_type, audio FROM diary_entries WHERE id = ?", (entry_id,)
            ).fetchone()
        if row is None:
            raise LookupError("Diary entry was not found.")
        return row

    def daily_moods_between(self, start: datetime, end: datetime, timezone: tzinfo) -> dict[date, Counter[str]]:
        """Count only saved mood tags from the first instant through the current instant."""
        if not self.path.is_file():
            return {}
        first, last = start.astimezone(UTC), end.astimezone(UTC)
        allowed = dict(MOOD_OPTIONS)
        counts: dict[date, Counter[str]] = {}
        with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
            if not connection.execute("SELECT 1 FROM sqlite_schema WHERE name = 'diary_entries'").fetchone():
                return {}
            rows = connection.execute(
                """
                SELECT created_at, mood FROM diary_entries
                WHERE mood <> '' AND julianday(created_at) BETWEEN julianday(?) AND julianday(?)
                """,
                (first.isoformat(), last.isoformat()),
            )
            for created_at, mood in rows:
                if mood not in allowed:
                    continue
                instant = datetime.fromisoformat(created_at)
                instant = instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant.astimezone(UTC)
                # SQLite date functions round to milliseconds, but recordings have microseconds.
                if first <= instant <= last:
                    day = instant.astimezone(timezone).date()
                    counts.setdefault(day, Counter())[mood] += 1
        return counts

    @staticmethod
    def _current(connection, entry_id: int, revision: str | None) -> tuple[str, str]:
        row = connection.execute("SELECT transcript, mood FROM diary_entries WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            raise LookupError("Diary entry was not found.")
        if revision is not None and revision != _revision(entry_id, *row):
            raise DiaryConflict("This memo changed on another page. Reopen it before making changes.")
        return row

    def read_mood(self, entry_id: int, *, revision: str | None = None) -> str:
        with self._connection() as connection:
            return self._current(connection, entry_id, revision)[1]

    def edit(self, entry_id: int, transcript: str | None, mood: str | None, *, revision: str | None = None) -> None:
        if transcript is None and mood is None:
            raise ValueError("Choose a transcript or mood to update.")
        if transcript is not None and len(transcript) > MAX_TRANSCRIPT_LENGTH:
            raise ValueError("Keep the transcript to 10,000 characters or fewer.")
        if mood and not any(mood == emoji for emoji, _ in MOOD_OPTIONS):
            raise ValueError("Choose a mood from the list.")
        with self._connection() as connection:
            # Compare and edit while holding the same write lock across devices.
            connection.execute("BEGIN IMMEDIATE")
            old_text, old_mood = self._current(connection, entry_id, revision)
            connection.execute(
                "UPDATE diary_entries SET transcript = ?, mood = ? WHERE id = ?",
                (old_text if transcript is None else transcript, old_mood if mood is None else mood, entry_id),
            )

    def delete(self, entry_id: int, *, revision: str | None = None) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._current(connection, entry_id, revision)
            connection.execute("DELETE FROM diary_entries WHERE id = ?", (entry_id,))


def _matches_recording_format(media_type: str, audio: bytes) -> bool:
    if media_type == "audio/webm":
        return audio.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in audio[:256]
    if media_type == "audio/mp4":
        file_type_size = int.from_bytes(audio[:4], "big")
        return audio[4:8] == b"ftyp" and 16 <= file_type_size <= len(audio) and file_type_size % 4 == 0
    if media_type == "audio/ogg" and len(audio) >= 28 and audio.startswith(b"OggS\0"):
        data_start = 27 + audio[26]
        first_page_size = data_start + sum(audio[27:data_start])
        return first_page_size <= len(audio) and audio[data_start:first_page_size].startswith(
            (b"OpusHead", b"\x01vorbis")
        )
    return False
