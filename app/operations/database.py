from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.application.migrations import APPLICATION_MIGRATIONS


BACKUP_PREFIX = "personal_ops_"
BACKUP_SUFFIX = ".db"


@dataclass(frozen=True, slots=True)
class DatabaseHealth:
    integrity: str
    foreign_key_violations: int
    current_version: int
    expected_version: int
    expected_schema: bool
    size_bytes: int

    @property
    def ok(self) -> bool:
        return self.integrity == "ok" and self.foreign_key_violations == 0 and self.expected_schema


class DatabaseService:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path).resolve()

    @property
    def expected_version(self) -> int:
        return max(item.version for item in APPLICATION_MIGRATIONS)

    def check(self) -> DatabaseHealth:
        if not self.path.is_file():
            raise FileNotFoundError(f"Database does not exist: {self.path.name}")
        try:
            with closing(sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)) as connection:
                integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
                integrity = "ok" if integrity_rows == [("ok",)] else "; ".join(str(row[0]) for row in integrity_rows[:5])
                violations = len(connection.execute("PRAGMA foreign_key_check").fetchall())
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                expected_schema = {"schema_migrations", "articles"} <= tables
                current = 0
                if "schema_migrations" in tables:
                    row = connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
                    current = int(row[0])
        except sqlite3.DatabaseError as exc:
            raise RuntimeError("Database could not be opened or is damaged") from exc
        return DatabaseHealth(integrity, violations, current, self.expected_version, expected_schema, self.path.stat().st_size)

    def export_json(self, destination: Path | str) -> Path:
        health = self.check()
        if not health.ok:
            raise RuntimeError("Export refused because database integrity failed")
        target = Path(destination).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError(f"Export already exists: {target.name}")
        excluded = {"schema_migrations", "sqlite_sequence", "knowledge_embeddings", "knowledge_chunks"}
        with closing(sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name") if row[0] not in excluded and not row[0].startswith(("sqlite_", "knowledge_chunks_fts"))]
            data = {table: [dict(row) for row in connection.execute(f'SELECT * FROM "{table}"')] for table in tables}
        document = {"format": "personal-ops-export", "version": 1, "created_at": datetime.now(UTC).isoformat(), "schema_version": health.current_version, "data": data}
        target.write_text(json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8")
        return target


class BackupService:
    def __init__(self, database_path: Path | str, backup_directory: Path | str, *, keep_last: int = 10) -> None:
        self.database_path = Path(database_path).resolve()
        self.backup_directory = Path(backup_directory).resolve()
        if not 1 <= keep_last <= 100:
            raise ValueError("keep_last must be from 1 to 100")
        self.keep_last = keep_last

    def create(self, *, label: str = "", now: datetime | None = None, protect: set[Path] | None = None) -> Path:
        health = DatabaseService(self.database_path).check()
        if not health.ok:
            raise RuntimeError("Backup refused because source database integrity failed")
        self.backup_directory.mkdir(parents=True, exist_ok=True)
        timestamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%d_%H%M%S_%f")
        suffix = f"_{_safe_label(label)}" if label else ""
        target = self.backup_directory / f"{BACKUP_PREFIX}{timestamp}{suffix}{BACKUP_SUFFIX}"
        if target.exists():
            raise FileExistsError(f"Backup already exists: {target.name}")
        with closing(sqlite3.connect(self.database_path)) as source, closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
        if not DatabaseService(target).check().ok:
            target.unlink(missing_ok=True)
            raise RuntimeError("Backup verification failed")
        self._apply_retention(exclude={target.resolve(), *(item.resolve() for item in (protect or set()))})
        return target

    def list(self) -> tuple[Path, ...]:
        if not self.backup_directory.is_dir():
            return ()
        return tuple(sorted((item.resolve() for item in self.backup_directory.glob(f"{BACKUP_PREFIX}*{BACKUP_SUFFIX}") if item.is_file()), key=lambda item: item.stat().st_mtime, reverse=True))

    def validate_restore(self, backup: Path | str) -> DatabaseHealth:
        source = Path(backup).resolve()
        if source.parent != self.backup_directory or not source.name.startswith(BACKUP_PREFIX) or source.suffix != BACKUP_SUFFIX:
            raise ValueError("Restore source must be a known Personal Ops backup in the configured backup directory")
        health = DatabaseService(source).check()
        if not health.ok or health.current_version != health.expected_version:
            raise RuntimeError("Restore source failed schema or integrity validation")
        return health

    def restore(self, backup: Path | str, *, confirmed: bool = False, dry_run: bool = False) -> tuple[Path, Path | None]:
        source = Path(backup).resolve()
        self.validate_restore(source)
        if dry_run:
            return source, None
        if not confirmed:
            raise PermissionError("Restore requires explicit confirmation (--yes)")
        pre_restore = self.create(label="pre_restore", protect={source})
        temporary = self.database_path.with_name(f".{self.database_path.name}.restore.tmp")
        temporary.unlink(missing_ok=True)
        try:
            with closing(sqlite3.connect(source)) as backup_connection, closing(sqlite3.connect(temporary)) as destination:
                backup_connection.backup(destination)
            if not DatabaseService(temporary).check().ok:
                raise RuntimeError("Restored temporary database failed integrity validation")
            for suffix in ("-wal", "-shm"):
                self.database_path.with_name(self.database_path.name + suffix).unlink(missing_ok=True)
            os.replace(temporary, self.database_path)
            final = DatabaseService(self.database_path).check()
            if not final.ok or final.current_version != final.expected_version:
                raise RuntimeError("Restored database failed final integrity validation")
        finally:
            temporary.unlink(missing_ok=True)
            for suffix in ("-wal", "-shm"):
                temporary.with_name(temporary.name + suffix).unlink(missing_ok=True)
        return source, pre_restore

    def _apply_retention(self, *, exclude: set[Path]) -> None:
        candidates = [item for item in self.list() if item.resolve() not in exclude]
        keep_others = max(0, self.keep_last - len(exclude))
        for stale in candidates[keep_others:]:
            if stale.resolve() == self.database_path or stale.parent != self.backup_directory:
                raise RuntimeError("Unsafe backup retention target refused")
            stale.unlink()


def _safe_label(value: str) -> str:
    normalized = "_".join(part for part in value.casefold().replace("-", " ").replace("_", " ").split() if part.isalnum())
    if not normalized or len(normalized) > 40:
        raise ValueError("Backup label must contain short letters or numbers")
    return normalized
