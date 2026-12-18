from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from hashlib import sha256
from pathlib import Path
import re
import sqlite3
from uuid import UUID, uuid4

from app.application.profile import private_profile_path


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Keep the final UTC day available for conversion to time zones ahead of UTC.
_MAX_FINISHED_AT = 253_402_214_399_999
_SESSION_SELECT = "SELECT id, finished_at, minutes, todo_id, course_id, local_class_id, bookmark FROM focus_sessions"
MAX_BOOKMARK_LENGTH = 180


class BookmarkConflict(Exception):
    """Another editor changed this session's bookmark."""


def _bookmark(value: object) -> str:
    if not isinstance(value, str) or "\x00" in value or re.search(r"[\ud800-\udfff]", value):
        raise ValueError("Enter valid text for the focus bookmark.")
    text = " ".join(value.split())
    if len(text) > MAX_BOOKMARK_LENGTH:
        raise ValueError(f"Keep the focus bookmark to {MAX_BOOKMARK_LENGTH} characters or fewer.")
    return text


def private_focus_path() -> Path:
    return private_profile_path().parent.parent / "focus" / "focus-history.sqlite3"


def _identifier(value: object, message: str) -> UUID:
    if not isinstance(value, str) or len(value) not in (32, 36):
        raise ValueError(message)
    try:
        return UUID(value)
    except ValueError:
        raise ValueError(message) from None


@dataclass(frozen=True, slots=True)
class FocusSession:
    id: str
    finished_at: str
    minutes: int
    todo_id: str
    course_id: int | None = None
    local_class_id: str | None = None
    bookmark: str = ""

    @property
    def bookmark_revision(self) -> str:
        return sha256(f"{self.id}\x00{self.bookmark}".encode("utf-8")).hexdigest()

    @classmethod
    def from_client(
        cls, session_id: object, finished_at: object, minutes: object, todo_id: object, bookmark: object = "",
    ) -> FocusSession:
        identifier = _identifier(session_id, "Choose a valid focus session.")
        if type(finished_at) is not int or not 0 <= finished_at <= _MAX_FINISHED_AT:
            raise ValueError("Choose a valid finish time for the focus session.")
        if type(minutes) is not int or not 1 <= minutes <= 120:
            raise ValueError("Focus time must be between 1 and 120 minutes.")
        task = "" if todo_id == "" else _identifier(todo_id, "Choose a valid to-do.").hex
        return cls(
            str(identifier), (_EPOCH + timedelta(milliseconds=finished_at)).isoformat(), minutes, task,
            bookmark=_bookmark(bookmark),
        )


@dataclass(frozen=True, slots=True)
class FocusClass:
    id: str
    title: str
    archived: bool


class FocusHistory:
    """Save finished focus sessions in the owner's private data directory."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connection(self, *, create: bool = False):
        if create:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            database = sqlite3.connect(self.path)
        else:
            if not self.path.is_file():
                yield None
                return
            database = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=rw", uri=True)

        with closing(database), database:
            database.execute("PRAGMA secure_delete = ON")
            database.execute("PRAGMA foreign_keys = ON")
            version = database.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not create and not self._has_sessions(database):
                yield None
                return
            if version < 5:
                self._migrate(database)
            yield database

    @staticmethod
    def _has_sessions(database: sqlite3.Connection) -> bool:
        return database.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'focus_sessions'"
        ).fetchone() is not None

    @staticmethod
    def _migrate(database: sqlite3.Connection) -> None:
        database.execute("BEGIN IMMEDIATE")
        version = database.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            database.execute(
                """
                CREATE TABLE IF NOT EXISTS focus_sessions (
                    id TEXT PRIMARY KEY,
                    finished_at TEXT NOT NULL,
                    minutes INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 120),
                    todo_id TEXT NOT NULL
                )
                """
            )
        if version < 2:
            database.execute("ALTER TABLE focus_sessions ADD COLUMN course_id INTEGER CHECK (course_id > 0)")
        if version < 3:
            database.execute(
                """
                CREATE TABLE focus_classes (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    title_key TEXT NOT NULL UNIQUE,
                    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1))
                )
                """
            )
            database.execute(
                "ALTER TABLE focus_sessions ADD COLUMN local_class_id TEXT REFERENCES focus_classes(id) "
                "CHECK (local_class_id IS NULL OR course_id IS NULL)"
            )
        if version < 4:
            database.execute(
                """
                CREATE TABLE weekly_focus_goal (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    minutes INTEGER NOT NULL CHECK (typeof(minutes) = 'integer' AND minutes BETWEEN 1 AND 10080)
                )
                """
            )
        if version < 5:
            database.execute(
                "ALTER TABLE focus_sessions ADD COLUMN bookmark TEXT NOT NULL DEFAULT '' "
                f"CHECK (length(bookmark) <= {MAX_BOOKMARK_LENGTH})"
            )
            database.execute("CREATE INDEX focus_by_todo ON focus_sessions(todo_id, finished_at DESC, id DESC)")
            database.execute("PRAGMA user_version = 5")
        database.commit()

    def weekly_goal(self) -> int | None:
        with self._connection() as database:
            if database is None:
                return None
            row = database.execute("SELECT minutes FROM weekly_focus_goal WHERE id = 1").fetchone()
            return row[0] if row is not None else None

    def set_weekly_goal(self, minutes: int | None) -> None:
        if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 10_080):
            raise ValueError("Choose a weekly focus goal between 1 and 10,080 whole minutes.")
        with self._connection(create=minutes is not None) as database:
            if database is None:
                return
            if minutes is None:
                database.execute("DELETE FROM weekly_focus_goal WHERE id = 1")
                return
            database.execute(
                """
                INSERT INTO weekly_focus_goal (id, minutes) VALUES (1, ?)
                ON CONFLICT (id) DO UPDATE SET minutes = excluded.minutes
                """,
                (minutes,),
            )

    def recent(
        self, limit: int = 20, *, course_id: int | None = None, local_class_id: str | None = None,
    ) -> tuple[FocusSession, ...]:
        if type(limit) is not int or limit < 1:
            raise ValueError("Choose a positive history limit.")
        with self._connection() as database:
            if database is None:
                return ()
            rows = database.execute(
                _SESSION_SELECT + """
                WHERE (? IS NULL OR course_id = ?) AND (? IS NULL OR local_class_id = ?)
                ORDER BY finished_at DESC, id DESC LIMIT ?
                """,
                (course_id, course_id, local_class_id, local_class_id, limit),
            )
            return tuple(FocusSession(*row) for row in rows)

    def minutes_by_todo(self) -> dict[str, int]:
        with self._connection() as database:
            if database is None:
                return {}
            return dict(database.execute(
                "SELECT todo_id, SUM(minutes) FROM focus_sessions WHERE todo_id <> '' GROUP BY todo_id"
            ))

    def class_minutes_between(
        self, start: datetime, end: datetime,
    ) -> dict[tuple[int | None, str | None], int]:
        with self._connection() as database:
            if database is None:
                return {}
            rows = database.execute(
                """
                SELECT course_id, local_class_id, SUM(minutes) FROM focus_sessions
                WHERE julianday(finished_at) >= julianday(?) AND julianday(finished_at) < julianday(?)
                GROUP BY course_id, local_class_id
                """,
                (start.isoformat(), end.isoformat()),
            )
            return {(course_id, class_id): minutes for course_id, class_id, minutes in rows}

    def daily_totals_between(
        self, start: datetime, end: datetime, timezone: tzinfo, *,
        course_id: int | None = None, local_class_id: str | None = None,
    ) -> dict[date, tuple[int, int]]:
        """Return minutes and session counts by local completion date."""
        totals: dict[date, tuple[int, int]] = {}
        with self._connection() as database:
            if database is None:
                return totals
            rows = database.execute(
                """
                SELECT finished_at, minutes FROM focus_sessions
                WHERE julianday(finished_at) >= julianday(?) AND julianday(finished_at) < julianday(?)
                    AND (? IS NULL OR course_id = ?) AND (? IS NULL OR local_class_id = ?)
                """,
                (start.isoformat(), end.isoformat(), course_id, course_id, local_class_id, local_class_id),
            )
            for finished_at, minutes in rows:
                completed = datetime.fromisoformat(finished_at)
                if completed.tzinfo is None:
                    completed = completed.replace(tzinfo=UTC)
                day = completed.astimezone(timezone).date()
                total, count = totals.get(day, (0, 0))
                totals[day] = (total + minutes, count + 1)
        return totals

    def find(self, session_id: UUID) -> FocusSession | None:
        with self._connection() as database:
            if database is None:
                return None
            row = database.execute(_SESSION_SELECT + " WHERE id = ?", (str(session_id),)).fetchone()
            return FocusSession(*row) if row is not None else None

    def latest_for_todo(self, todo_id: str) -> FocusSession | None:
        """A blank bookmark on the latest session supersedes older suggestions."""
        if todo_id == "":
            return None
        task = _identifier(todo_id, "Choose a valid to-do.").hex
        with self._connection() as database:
            if database is None:
                return None
            row = database.execute(
                _SESSION_SELECT + " WHERE todo_id = ? ORDER BY finished_at DESC, id DESC LIMIT 1", (task,),
            ).fetchone()
            return FocusSession(*row) if row is not None else None

    def set_bookmark(self, session_id: str, bookmark: str, revision: str) -> FocusSession:
        identifier = str(_identifier(session_id, "Choose a valid focus session."))
        text = _bookmark(bookmark)
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{64}", revision):
            raise ValueError("Open the focus session again before editing its bookmark.")
        with self._connection() as database:
            if database is None:
                raise LookupError("Focus session not found.")
            database.execute("BEGIN IMMEDIATE")
            row = database.execute(_SESSION_SELECT + " WHERE id = ?", (identifier,)).fetchone()
            if row is None:
                raise LookupError("Focus session not found.")
            current = FocusSession(*row)
            if revision != current.bookmark_revision:
                raise BookmarkConflict("This bookmark changed. Review the latest version and try again.")
            database.execute("UPDATE focus_sessions SET bookmark = ? WHERE id = ?", (text, identifier))
            return replace(current, bookmark=text)

    def minutes_by_course(self) -> dict[int, int]:
        with self._connection() as database:
            if database is None:
                return {}
            return dict(database.execute(
                "SELECT course_id, SUM(minutes) FROM focus_sessions WHERE course_id IS NOT NULL GROUP BY course_id"
            ))

    def minutes_by_local_class(self) -> dict[str, int]:
        with self._connection() as database:
            if database is None:
                return {}
            return dict(database.execute(
                "SELECT local_class_id, SUM(minutes) FROM focus_sessions "
                "WHERE local_class_id IS NOT NULL GROUP BY local_class_id"
            ))

    def classes(self) -> tuple[FocusClass, ...]:
        with self._connection() as database:
            if database is None:
                return ()
            return tuple(FocusClass(identifier, title, bool(archived)) for identifier, title, archived in database.execute(
                "SELECT id, title, archived FROM focus_classes ORDER BY archived, title_key"
            ))

    def create_class(self, title: str) -> FocusClass:
        title = self._class_title(title)
        identifier = uuid4().hex
        try:
            with self._connection(create=True) as database:
                database.execute(
                    "INSERT INTO focus_classes (id, title, title_key) VALUES (?, ?, ?)",
                    (identifier, title, title.casefold()),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError("A focus class already has that name.") from exc
        return FocusClass(identifier, title, False)

    def rename_class(self, class_id: str, title: str) -> None:
        title = self._class_title(title)
        identifier = _identifier(class_id, "Choose a valid class.").hex
        try:
            with self._connection() as database:
                if database is None or not database.execute(
                    "UPDATE focus_classes SET title = ?, title_key = ? WHERE id = ?",
                    (title, title.casefold(), identifier),
                ).rowcount:
                    raise LookupError("Focus class not found.")
        except sqlite3.IntegrityError as exc:
            raise ValueError("A focus class already has that name.") from exc

    def set_class_archived(self, class_id: str, archived: bool) -> None:
        identifier = _identifier(class_id, "Choose a valid class.").hex
        with self._connection() as database:
            if database is None or not database.execute(
                "UPDATE focus_classes SET archived = ? WHERE id = ?", (archived, identifier),
            ).rowcount:
                raise LookupError("Focus class not found.")

    @staticmethod
    def _class_title(title: str) -> str:
        trimmed = " ".join(title.split())
        if not 1 <= len(trimmed) <= 100:
            raise ValueError("Enter a class name between 1 and 100 characters.")
        return trimmed

    def save(self, session: FocusSession) -> FocusSession:
        """Return the persisted value, including any later edits on a retry."""
        bookmark = _bookmark(session.bookmark)
        with self._connection(create=True) as database:
            inserted = database.execute(
                """
                INSERT INTO focus_sessions (id, finished_at, minutes, todo_id, course_id, local_class_id, bookmark)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO NOTHING
                """,
                (session.id, session.finished_at, session.minutes, session.todo_id, session.course_id,
                 session.local_class_id, bookmark),
            ).rowcount
            if inserted:
                return replace(session, bookmark=bookmark)
            row = database.execute(_SESSION_SELECT + " WHERE id = ?", (session.id,)).fetchone()
            return FocusSession(*row)

    def assign_course(self, session_id: str, course_id: int | None) -> None:
        identifier = _identifier(session_id, "Choose a valid focus session.")
        if course_id is not None and (type(course_id) is not int or not 0 < course_id <= 2**63 - 1):
            raise ValueError("Choose a valid class.")
        with self._connection() as database:
            if database is None or not database.execute(
                "UPDATE focus_sessions SET course_id = ?, local_class_id = NULL WHERE id = ?",
                (course_id, str(identifier)),
            ).rowcount:
                raise LookupError("Focus session not found.")

    def assign_local_class(self, session_id: str, class_id: str) -> None:
        session = _identifier(session_id, "Choose a valid focus session.")
        identifier = _identifier(class_id, "Choose a valid class.").hex
        with self._connection() as database:
            if database is None or not database.execute(
                """
                UPDATE focus_sessions SET local_class_id = ?, course_id = NULL
                WHERE id = ? AND EXISTS (SELECT 1 FROM focus_classes WHERE id = ? AND archived = 0)
                """,
                (identifier, str(session), identifier),
            ).rowcount:
                raise LookupError("Focus session or active class not found.")

    def detach_todo(self, todo_id: str) -> None:
        with self._connection() as database:
            if database is not None:
                database.execute("UPDATE focus_sessions SET todo_id = '' WHERE todo_id = ?", (todo_id,))

    def delete(self, session_id: str) -> None:
        identifier = _identifier(session_id, "Choose a valid focus session.")
        with self._connection() as database:
            if database is not None:
                database.execute("DELETE FROM focus_sessions WHERE id = ?", (str(identifier),))
