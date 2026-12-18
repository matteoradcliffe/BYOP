from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .database import SQLiteDatabase


MigrationStep = Callable[[sqlite3.Connection], None]


@dataclass(frozen=True, slots=True)
class Migration:
    """One immutable, globally numbered SQLite schema change."""

    version: int
    name: str
    upgrade: MigrationStep

    def __post_init__(self) -> None:
        if self.version < 1:
            raise ValueError("Migration versions must be positive integers")
        if not self.name.strip():
            raise ValueError("Migration names cannot be empty")


@dataclass(frozen=True, slots=True)
class AppliedMigration:
    version: int
    name: str
    applied_at: datetime


class MigrationConflictError(RuntimeError):
    """Raised when an applied migration number is reused with another name."""


class MigrationOrderError(RuntimeError):
    """Raised when the migration registry or stored history has a version gap."""


class MigrationRunner:
    """Apply numbered migrations once and record them in the shared database."""

    def __init__(
        self,
        path_or_database: Path | str | SQLiteDatabase,
        migrations: Iterable[Migration],
    ) -> None:
        self.database = (
            path_or_database
            if isinstance(path_or_database, SQLiteDatabase)
            else SQLiteDatabase(path_or_database)
        )
        self.migrations = self._validated(migrations)

    def run(self) -> tuple[AppliedMigration, ...]:
        with self.database.connect() as connection:
            self._initialize_table(connection)
            connection.commit()
            self._validate_history(connection)

            for migration in self.migrations:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    row = connection.execute(
                        "SELECT name FROM schema_migrations WHERE version = ?",
                        (migration.version,),
                    ).fetchone()
                    if row is not None:
                        if row["name"] != migration.name:
                            raise MigrationConflictError(
                                f"Migration {migration.version:03d} is already recorded "
                                f"as {row['name']!r}, not {migration.name!r}"
                            )
                        connection.commit()
                        continue

                    migration.upgrade(connection)
                    connection.execute(
                        """
                        INSERT INTO schema_migrations (version, name, applied_at)
                        VALUES (?, ?, ?)
                        """,
                        (migration.version, migration.name, datetime.now(UTC).isoformat()),
                    )
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
        return self.applied()

    def applied(self) -> tuple[AppliedMigration, ...]:
        with self.database.connect() as connection:
            self._initialize_table(connection)
            rows = connection.execute(
                """
                SELECT version, name, applied_at
                FROM schema_migrations
                ORDER BY version ASC
                """
            ).fetchall()
        return tuple(
            AppliedMigration(
                version=row["version"],
                name=row["name"],
                applied_at=datetime.fromisoformat(row["applied_at"]).astimezone(UTC),
            )
            for row in rows
        )

    @staticmethod
    def _initialize_table(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )

    @staticmethod
    def _validated(migrations: Iterable[Migration]) -> tuple[Migration, ...]:
        ordered = tuple(sorted(migrations, key=lambda migration: migration.version))
        versions = [migration.version for migration in ordered]
        if len(versions) != len(set(versions)):
            raise ValueError("Migration versions must be unique")
        names = [migration.name for migration in ordered]
        if len(names) != len(set(names)):
            raise ValueError("Migration names must be unique")
        if versions and versions != list(range(1, versions[-1] + 1)):
            raise MigrationOrderError(
                "Migration registries must start at version 1 and contain no gaps"
            )
        return ordered

    @staticmethod
    def _validate_history(connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
        versions = [int(row["version"]) for row in rows]
        if versions and versions != list(range(1, versions[-1] + 1)):
            raise MigrationOrderError(
                "Stored migration history is out of order or contains a gap"
            )


def run_migrations(
    path_or_database: Path | str | SQLiteDatabase,
    migrations: Iterable[Migration],
) -> tuple[AppliedMigration, ...]:
    """Convenience entry point for module repository initialization."""

    return MigrationRunner(path_or_database, migrations).run()


__all__ = [
    "AppliedMigration",
    "Migration",
    "MigrationConflictError",
    "MigrationOrderError",
    "MigrationRunner",
    "run_migrations",
]
