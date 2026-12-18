from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.application.voice_diary import private_data_directory


def backup_status_path() -> Path:
    return private_data_directory() / "backup-status.sqlite3"


@dataclass(frozen=True)
class BackupStatus:
    verification_id: str
    label: str
    verified_at: datetime
    current: bool
    copied_at: datetime | None


_LATEST = """
    SELECT verification_id, archive, digest, verified_at, copied_at
    FROM backup_verifications ORDER BY verified_at DESC LIMIT 1
"""


def _file_stamp(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _unchanged(archive: Path, expected_digest: str) -> bool:
    try:
        before = archive.lstat()
        if not stat.S_ISREG(before.st_mode):
            return False
        with archive.open("rb") as handle:
            if _file_stamp(os.fstat(handle.fileno())) != _file_stamp(before):
                return False
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        after = archive.lstat()
    except OSError:
        return False
    return (
        digest == expected_digest and _file_stamp(before) == _file_stamp(after)
        and before.st_ctime_ns == after.st_ctime_ns
    )


class BackupStatusStore:
    """Track verification and owner copy confirmations outside the backup archive."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).absolute()

    def record_verification(self, archive: Path, digest: str) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS backup_verifications (
                    archive TEXT PRIMARY KEY,
                    verification_id TEXT NOT NULL UNIQUE,
                    digest TEXT NOT NULL,
                    verified_at TEXT NOT NULL,
                    copied_at TEXT
                )
            """)
            connection.execute("""
                INSERT INTO backup_verifications (archive, verification_id, digest, verified_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(archive) DO UPDATE SET
                    verification_id = excluded.verification_id,
                    copied_at = CASE WHEN digest = excluded.digest THEN copied_at ELSE NULL END,
                    digest = excluded.digest,
                    verified_at = excluded.verified_at
            """, (str(archive.absolute()), uuid4().hex, digest, datetime.now(UTC).isoformat()))

    def latest(self) -> BackupStatus | None:
        if not self.path.exists():
            return None
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as connection:
            ready = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'backup_verifications'"
            ).fetchone()
            if ready is None:
                return None
            row = connection.execute(_LATEST).fetchone()
        if row is None:
            return None
        verification_id, archive, digest, verified_at, copied_at = row
        archive_path = Path(archive)
        current = _unchanged(archive_path, digest)
        return BackupStatus(
            verification_id, archive_path.name, datetime.fromisoformat(verified_at), current,
            datetime.fromisoformat(copied_at) if copied_at and current else None,
        )

    def set_copy_confirmation(self, verification_id: str, copied: bool) -> bool:
        current = self.latest()
        if current is None or not current.current or current.verification_id != verification_id:
            return False
        copied_at = datetime.now(UTC).isoformat() if copied else None
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as connection, connection:
            updated = connection.execute("""
                UPDATE backup_verifications SET copied_at = ?
                WHERE verification_id = ? AND verification_id = (
                    SELECT verification_id FROM backup_verifications ORDER BY verified_at DESC LIMIT 1
                )
            """, (copied_at, verification_id))
        return updated.rowcount == 1
