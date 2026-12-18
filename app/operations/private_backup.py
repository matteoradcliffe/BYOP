from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import tempfile
import time
from collections.abc import Mapping
from contextlib import ExitStack, closing
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from app.operations.backup_encryption import decrypt_backup, encrypt_backup
from app.operations.backup_paths import BACKUP_FILES
from app.operations.backup_status import BackupStatusStore


PRIVATE_BACKUP_SUFFIX = ".popsbackup"
_FORMAT = "personal-ops-private-backup"
_VERSION = 1
_MANIFEST = "manifest.json"
_MANIFEST_LIMIT = 16_384
_CHUNK_SIZE = 1024 * 1024
_CHANGED = "Personal Ops data changed while the backup was being copied. Pause edits and try again."
_LOGGER = logging.getLogger(__name__)


def _file_signature(path: Path) -> tuple[int, int, int, int] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("A backup source is not a regular file.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _sqlite_file(name: str) -> bool:
    return name.endswith((".db", ".sqlite3"))


def _source_signatures(sources: Mapping[str, Path]) -> dict[Path, tuple[int, int, int, int] | None]:
    signatures = {}
    for name, path in sources.items():
        signatures[path] = _file_signature(path)
        if _sqlite_file(name):
            wal = path.with_name(path.name + "-wal")
            signatures[wal] = _file_signature(wal)
    return signatures


def _snapshot_database(source: sqlite3.Connection, target: Path) -> None:
    deadline = time.monotonic() + 15

    def check_busy(status: int, _remaining: int, _total: int) -> None:
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() >= deadline:
            raise RuntimeError("A database stayed busy while making the backup. Pause edits and try again.")

    with closing(sqlite3.connect(target)) as destination:
        source.backup(destination, pages=512, progress=check_busy, sleep=0.05)


def _validate_file(path: Path, name: str) -> None:
    try:
        if _sqlite_file(name):
            # This is an isolated snapshot, so no SQLite journal sidecars are needed.
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
                connection.execute("PRAGMA trusted_schema = OFF")
                if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("SQLite integrity validation failed.")
                if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise ValueError("SQLite foreign-key validation failed.")
        elif name.endswith(".json"):
            with path.open(encoding="utf-8") as handle:
                json.load(handle)
        else:
            with path.open(encoding="utf-8") as handle:
                while handle.read(_CHUNK_SIZE):
                    pass
    except (ValueError, sqlite3.DatabaseError) as exc:
        raise ValueError(f"Backup data did not pass validation for {name}.") from exc


def _manifest_entries(document: object) -> dict[str, tuple[int, str]]:
    error = "Backup manifest is missing or invalid."
    if (
        not isinstance(document, dict)
        or document.get("format") != _FORMAT
        or type(document.get("version")) is not int
        or document["version"] != _VERSION
    ):
        raise ValueError(error)
    files = document.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= len(BACKUP_FILES):
        raise ValueError(error)
    entries = {}
    for entry in files:
        if not isinstance(entry, dict) or entry.keys() != {"path", "size", "sha256"}:
            raise ValueError(error)
        name, size, digest = entry["path"], entry["size"], entry["sha256"]
        if (
            not isinstance(name, str) or name not in BACKUP_FILES or name in entries
            or type(size) is not int or size < 0
            or not isinstance(digest, str) or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise ValueError(error)
        entries[name] = size, digest
    return entries


def _unpack_zip(payload: Path, destination: Path) -> tuple[str, ...]:
    try:
        with ZipFile(payload) as archive:
            members = archive.infolist()
            names = {member.filename for member in members}
            if (
                _MANIFEST not in names or names - BACKUP_FILES - {_MANIFEST}
                or len(members) != len(names)
                or any(
                    member.is_dir() or member.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG)
                    for member in members
                )
            ):
                raise ValueError("Backup contains unexpected files.")
            if archive.getinfo(_MANIFEST).file_size > _MANIFEST_LIMIT:
                raise ValueError("Backup manifest is too large.")
            entries = _manifest_entries(json.loads(archive.read(_MANIFEST)))
            if names != entries.keys() | {_MANIFEST}:
                raise ValueError("Backup files do not match the manifest.")
            for name, (size, expected_digest) in entries.items():
                if archive.getinfo(name).file_size != size:
                    raise ValueError(f"Backup file size did not match for {name}.")
                target = destination / name
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                digest = hashlib.sha256()
                written = 0
                with archive.open(name) as source, target.open("xb") as output:
                    while chunk := source.read(_CHUNK_SIZE):
                        written += len(chunk)
                        digest.update(chunk)
                        output.write(chunk)
                if written != size or digest.hexdigest() != expected_digest:
                    raise ValueError(f"Backup file integrity did not match for {name}.")
                _validate_file(target, name)
    except (BadZipFile, UnicodeDecodeError, json.JSONDecodeError, NotImplementedError) as exc:
        raise ValueError("Backup payload is invalid or damaged.") from exc
    return tuple(sorted(entries))


def _publish_directory(staged: Path, target: Path) -> None:
    if os.name == "nt":
        staged.rename(target)
        return
    # Reserve the name before renaming over our own empty directory on POSIX.
    target.mkdir(mode=0o700)
    try:
        staged.rename(target)
    except OSError:
        target.rmdir()
        raise


class PrivateBackupService:
    """Create and validate encrypted backups of explicitly selected local data."""

    def __init__(
        self, sources: Mapping[str, Path], backup_directory: Path, *, forbidden_root: Path | None = None,
        status_store: BackupStatusStore | None = None,
    ) -> None:
        if sources.keys() - BACKUP_FILES:
            raise ValueError("Backup sources include unexpected files.")
        self.sources = {name: Path(path).absolute() for name, path in sources.items()}
        self.backup_directory = Path(backup_directory)
        self.forbidden_root = forbidden_root.resolve() if forbidden_root is not None else None
        self.status_store = status_store

    def _new_target(self, path: Path) -> Path:
        if path.exists() or path.is_symlink():
            raise FileExistsError("Backup or recovery destination already exists.")
        target = path.resolve()
        if self.forbidden_root is not None and target.is_relative_to(self.forbidden_root):
            raise ValueError("Choose a destination outside the source checkout.")
        return target

    def _create_zip(self, payload: Path) -> None:
        snapshot = payload.with_name("snapshot")
        original = {name: _file_signature(path) for name, path in self.sources.items()}
        files = [name for name in sorted(original) if original[name] is not None]
        if not files:
            raise FileNotFoundError("No Personal Ops data files are available to back up.")

        with ExitStack() as stack, ZipFile(payload, "x", compression=ZIP_DEFLATED) as archive:
            connections = {}
            for name in files:
                if _sqlite_file(name):
                    uri = self.sources[name].resolve().as_uri() + "?mode=ro"
                    connections[name] = stack.enter_context(closing(sqlite3.connect(uri, uri=True, timeout=15)))
            versions = {
                name: connection.execute("PRAGMA data_version").fetchone()[0]
                for name, connection in connections.items()
            }
            signatures = _source_signatures(self.sources)
            if any(original[name] != signatures[path] for name, path in self.sources.items()):
                raise RuntimeError(_CHANGED)

            entries = []
            for name in files:
                if name in connections:
                    _snapshot_database(connections[name], snapshot)
                else:
                    shutil.copyfile(self.sources[name], snapshot)
                with snapshot.open("rb") as handle:
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
                entries.append({"path": name, "size": snapshot.stat().st_size, "sha256": digest})
                archive.write(snapshot, name)
                snapshot.unlink()

            if signatures != _source_signatures(self.sources) or any(
                connection.execute("PRAGMA data_version").fetchone()[0] != versions[name]
                for name, connection in connections.items()
            ):
                raise RuntimeError(_CHANGED)
            archive.writestr(_MANIFEST, json.dumps({
                "format": _FORMAT, "version": _VERSION,
                "created_at": datetime.now(UTC).isoformat(), "files": entries,
            }))

    def create(self, passphrase: str, *, output: Path | None = None) -> Path:
        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
        path = Path(output) if output is not None else (
            self.backup_directory / f"personal_ops_{timestamp}{PRIVATE_BACKUP_SUFFIX}"
        )
        if path.suffix != PRIVATE_BACKUP_SUFFIX:
            raise ValueError(f"Private backups use the {PRIVATE_BACKUP_SUFFIX} extension.")
        target = self._new_target(path)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="personal-ops-backup-") as work:
            payload = Path(work) / "snapshot.zip"
            self._create_zip(payload)
            with tempfile.TemporaryDirectory(prefix=".personal-ops-backup-", dir=target.parent) as staging:
                staged = Path(staging) / "snapshot.popsbackup"
                encrypt_backup(payload, staged, passphrase)
                payload.unlink()
                _, digest = self._verify_archive(staged, passphrase)
                if os.name == "nt":
                    staged.rename(target)
                else:
                    os.link(staged, target)
        self._record_verification(target, digest)
        return target

    def verify(self, archive: Path, passphrase: str) -> tuple[str, ...]:
        components, digest = self._verify_archive(archive, passphrase)
        self._record_verification(archive, digest)
        return components

    def _record_verification(self, archive: Path, digest: str) -> None:
        if self.status_store is not None:
            try:
                self.status_store.record_verification(archive, digest)
            except (OSError, sqlite3.DatabaseError):
                _LOGGER.warning("The verified archive is ready, but dashboard backup status could not be saved.")

    def _verify_archive(self, archive: Path, passphrase: str) -> tuple[tuple[str, ...], str]:
        with tempfile.TemporaryDirectory(prefix="personal-ops-verify-") as work:
            root = Path(work).resolve()
            payload = root / "snapshot.zip"
            digest = decrypt_backup(archive, payload, passphrase)
            return _unpack_zip(payload, root / "data"), digest

    def recover(self, archive: Path, passphrase: str, destination: Path) -> tuple[str, ...]:
        target = self._new_target(Path(destination))
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="personal-ops-recover-") as work:
            payload = Path(work) / "snapshot.zip"
            decrypt_backup(archive, payload, passphrase)
            with tempfile.TemporaryDirectory(prefix=".personal-ops-recover-", dir=target.parent) as staging:
                recovered = Path(staging).resolve() / "recovered"
                recovered.mkdir(mode=0o700)
                names = _unpack_zip(payload, recovered)
                _publish_directory(recovered, target)
        return names
