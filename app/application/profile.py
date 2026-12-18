from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from app.application.voice_diary import MOOD_OPTIONS, private_diary_path
from app.integrations.weather import WeatherCity


THEME_OPTIONS = (("system", "System"), ("light", "Light"), ("dark", "Dark"))
ACCENT_OPTIONS = (("clay", "Clay"), ("fern", "Fern"), ("ocean", "Ocean"), ("plum", "Plum"))
PROFILE_MOOD_OPTIONS = (*MOOD_OPTIONS, ("🎯", "Focused"))
AVATAR_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
AVATAR_MEDIA_TYPE = "image/webp"
MAX_AVATAR_BYTES = 10 * 1024 * 1024
MAX_AVATAR_PIXELS = 25_000_000
MAX_AVATAR_DIMENSION = 384
MAX_DISPLAY_NAME_LENGTH = 80

_THEME_LABELS = dict(THEME_OPTIONS)
_ACCENT_LABELS = dict(ACCENT_OPTIONS)
_MOOD_LABELS = dict(PROFILE_MOOD_OPTIONS)


def private_profile_path() -> Path:
    return private_diary_path().parent.parent / "profile" / "profile.sqlite3"


@dataclass(frozen=True, slots=True)
class Profile:
    display_name: str = ""
    theme: str = "system"
    accent: str = "clay"
    mood: str = ""
    has_avatar: bool = False

    @property
    def mood_label(self) -> str:
        return _MOOD_LABELS.get(self.mood, "")

    @property
    def initials(self) -> str:
        words = self.display_name.split()
        if not words:
            return "PO"
        if len(words) == 1:
            return words[0][0].upper()
        return (words[0][0] + words[-1][0]).upper()


@dataclass(frozen=True, slots=True)
class DashboardLayout:
    nav_order: tuple[str, ...] = ()
    home_order: tuple[str, ...] = ()


class ProfileStore:
    """Store owner preferences in a database separate from the normal app export."""

    def __init__(self, path: Path, timezone_name: str) -> None:
        self.path = path
        self.timezone = ZoneInfo(timezone_name)

    def _today(self) -> str:
        return datetime.now(self.timezone).date().isoformat()

    def _fetchone(self, statement: str, parameters: tuple = (), *, table: str = "owner_profile"):
        if not self.path.is_file():
            return None
        database_uri = f"{self.path.resolve().as_uri()}?mode=rw"
        with closing(sqlite3.connect(database_uri, uri=True)) as connection:
            if not self._has_table(connection, table):
                return None
            return connection.execute(statement, parameters).fetchone()

    @staticmethod
    def _has_table(connection: sqlite3.Connection, table: str) -> bool:
        return connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?", (table,)
        ).fetchone() is not None

    @contextmanager
    def _write_database(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("PRAGMA secure_delete = ON")
            yield connection

    @contextmanager
    def _write(self):
        with self._write_database() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS owner_profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    display_name TEXT NOT NULL DEFAULT '',
                    theme TEXT NOT NULL DEFAULT 'system',
                    accent TEXT NOT NULL DEFAULT 'clay',
                    mood TEXT NOT NULL DEFAULT '',
                    mood_date TEXT NOT NULL DEFAULT '',
                    avatar BLOB
                )
                """
            )
            connection.execute("INSERT OR IGNORE INTO owner_profile (id) VALUES (1)")
            yield connection

    def get(self) -> Profile:
        row = self._fetchone(
            """
            SELECT display_name, theme, accent, mood, mood_date, avatar IS NOT NULL
            FROM owner_profile WHERE id = 1
            """
        )
        if row is None:
            return Profile()
        name, theme, accent, mood, mood_date, has_avatar = row
        return Profile(name, theme, accent, mood if mood_date == self._today() else "", bool(has_avatar))

    def update_preferences(self, display_name: str, theme: str, accent: str) -> None:
        display_name = " ".join(display_name.split())
        if len(display_name) > MAX_DISPLAY_NAME_LENGTH:
            raise ValueError("Keep the display name to 80 characters or fewer.")
        if theme not in _THEME_LABELS:
            raise ValueError("Choose a theme from the list.")
        if accent not in _ACCENT_LABELS:
            raise ValueError("Choose an accent color from the list.")
        with self._write() as connection:
            connection.execute(
                "UPDATE owner_profile SET display_name = ?, theme = ?, accent = ? WHERE id = 1",
                (display_name, theme, accent),
            )

    def set_mood(self, mood: str) -> None:
        if mood and mood not in _MOOD_LABELS:
            raise ValueError("Choose a mood from the list.")
        with self._write() as connection:
            connection.execute(
                "UPDATE owner_profile SET mood = ?, mood_date = ? WHERE id = 1",
                (mood, self._today() if mood else ""),
            )

    def read_avatar(self) -> bytes | None:
        row = self._fetchone("SELECT avatar FROM owner_profile WHERE id = 1")
        return row[0] if row else None

    def set_avatar(self, media_type: str, content: bytes) -> None:
        avatar = _normalize_avatar(media_type, content)
        with self._write() as connection:
            connection.execute("UPDATE owner_profile SET avatar = ? WHERE id = 1", (avatar,))

    def remove_avatar(self) -> None:
        if self.path.is_file():
            with self._write() as connection:
                connection.execute("UPDATE owner_profile SET avatar = NULL WHERE id = 1")

    def read_layout(self) -> DashboardLayout:
        row = self._fetchone(
            "SELECT nav_order, home_order FROM owner_layout WHERE id = 1", table="owner_layout"
        )
        if row is None:
            return DashboardLayout()
        return DashboardLayout(_decode_order(row[0]), _decode_order(row[1]))

    def save_layout(self, layout: DashboardLayout) -> None:
        with self._write_database() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS owner_layout (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    nav_order TEXT NOT NULL,
                    home_order TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                INSERT INTO owner_layout (id, nav_order, home_order) VALUES (1, ?, ?)
                ON CONFLICT (id) DO UPDATE SET nav_order = excluded.nav_order,
                    home_order = excluded.home_order
                """,
                (json.dumps(layout.nav_order), json.dumps(layout.home_order)),
            )

    def reset_layout(self) -> None:
        if not self.path.is_file():
            return
        with self._write_database() as connection:
            if self._has_table(connection, "owner_layout"):
                connection.execute("DELETE FROM owner_layout WHERE id = 1")

    def read_weekly_priorities(self, week_of: date) -> tuple[str, ...]:
        row = self._fetchone(
            "SELECT todo_ids FROM owner_weekly_priorities WHERE week_of = ?",
            (week_of.isoformat(),),
            table="owner_weekly_priorities",
        )
        return _decode_order(row[0]) if row is not None else ()

    def save_weekly_priorities(self, week_of: date, todo_ids: tuple[str, ...]) -> None:
        with self._write_database() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS owner_weekly_priorities (
                    week_of TEXT PRIMARY KEY,
                    todo_ids TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                INSERT INTO owner_weekly_priorities (week_of, todo_ids) VALUES (?, ?)
                ON CONFLICT (week_of) DO UPDATE SET todo_ids = excluded.todo_ids
                """,
                (week_of.isoformat(), json.dumps(todo_ids)),
            )

    def read_today_priorities(self, day: date) -> tuple[str, ...]:
        row = self._fetchone(
            "SELECT todo_ids FROM owner_daily_priorities WHERE day = ?",
            (day.isoformat(),),
            table="owner_daily_priorities",
        )
        return _decode_order(row[0]) if row is not None else ()

    def save_today_priorities(self, day: date, todo_ids: tuple[str, ...]) -> None:
        if len(todo_ids) > 3 or len(set(todo_ids)) != len(todo_ids):
            raise ValueError("Choose up to three different priorities.")
        with self._write_database() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS owner_daily_priorities (
                    day TEXT PRIMARY KEY,
                    todo_ids TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                INSERT INTO owner_daily_priorities (day, todo_ids) VALUES (?, ?)
                ON CONFLICT (day) DO UPDATE SET todo_ids = excluded.todo_ids
                """,
                (day.isoformat(), json.dumps(todo_ids)),
            )

    def read_weather_city(self) -> WeatherCity | None:
        row = self._fetchone(
            "SELECT city_id, label, latitude, longitude FROM owner_weather WHERE id = 1",
            table="owner_weather",
        )
        return WeatherCity(*row) if row is not None else None

    def set_weather_city(self, city: WeatherCity) -> None:
        with self._write_database() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS owner_weather (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    city_id INTEGER NOT NULL CHECK (city_id > 0),
                    label TEXT NOT NULL,
                    latitude REAL NOT NULL CHECK (latitude BETWEEN -90 AND 90),
                    longitude REAL NOT NULL CHECK (longitude BETWEEN -180 AND 180)
                )
                """
            )
            connection.execute(
                """
                INSERT INTO owner_weather (id, city_id, label, latitude, longitude) VALUES (1, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET city_id = excluded.city_id, label = excluded.label,
                    latitude = excluded.latitude, longitude = excluded.longitude
                """,
                (city.id, city.label, city.latitude, city.longitude),
            )

    def clear_weather_city(self) -> None:
        if not self.path.is_file():
            return
        with self._write_database() as connection:
            if self._has_table(connection, "owner_weather"):
                connection.execute("DELETE FROM owner_weather WHERE id = 1")


def _decode_order(value: str) -> tuple[str, ...]:
    try:
        order = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return ()
    if isinstance(order, list) and all(isinstance(key, str) for key in order):
        return tuple(order)
    return ()


class AvatarTooLarge(ValueError):
    pass


def _normalize_avatar(media_type: str, content: bytes) -> bytes:
    from PIL import Image, ImageOps

    if len(content) > MAX_AVATAR_BYTES:
        raise AvatarTooLarge("The photo exceeds the 10 MB limit.")
    try:
        with Image.open(BytesIO(content), formats=tuple(AVATAR_FORMATS.values())) as image:
            if image.format != AVATAR_FORMATS.get(media_type):
                raise ValueError("Declared photo format differs from its contents.")
            if image.width * image.height > MAX_AVATAR_PIXELS:
                raise AvatarTooLarge("Choose a photo with 25 megapixels or fewer.")
            oriented = ImageOps.exif_transpose(image)
            oriented.thumbnail((MAX_AVATAR_DIMENSION, MAX_AVATAR_DIMENSION), Image.Resampling.LANCZOS)
            mode = "RGBA" if "A" in oriented.getbands() or "transparency" in oriented.info else "RGB"
            clean = Image.new(mode, oriented.size)
            clean.paste(oriented.convert(mode))
    except Image.DecompressionBombError:
        raise AvatarTooLarge("Choose a photo with 25 megapixels or fewer.") from None
    except AvatarTooLarge:
        raise
    except (OSError, SyntaxError, ValueError):
        raise ValueError("The photo is invalid or does not match its file format.") from None

    output = BytesIO()
    clean.save(output, format="WEBP", quality=86)
    return output.getvalue()
