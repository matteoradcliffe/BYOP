from __future__ import annotations

import argparse
import getpass
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

from app.application.migrations import migrate_application_database
from app.core.config import AppSettings, PROJECT_ROOT
from app.operations.database import BackupService, DatabaseService
from app.operations.preflight import CheckStatus, PreflightService
from app.operations.security import git_safety, scan_tracked_files


OPERATIONS_COMMANDS = frozenset({"doctor", "setup", "db", "backup", "export", "security", "release-check", "version"})


def register_operations_commands(subparsers: argparse._SubParsersAction) -> None:
    doctor = subparsers.add_parser("doctor", help="Run sanitized readiness diagnostics")
    doctor.add_argument("--json", action="store_true", dest="as_json")
    setup = subparsers.add_parser("setup", help="Initialize local structural requirements only")
    setup_sub = setup.add_subparsers(dest="setup_action", required=True)
    setup_sub.add_parser("status")
    setup_sub.add_parser("init")
    db = subparsers.add_parser("db", help="Inspect the local SQLite database")
    db_sub = db.add_subparsers(dest="db_action", required=True)
    db_sub.add_parser("check")
    db_sub.add_parser("status")
    migrate = db_sub.add_parser("migrate")
    migrate.add_argument("--backup", action="store_true", required=True)
    backup = subparsers.add_parser("backup", help="Create, list, or restore verified local backups")
    backup_sub = backup.add_subparsers(dest="backup_action", required=True)
    backup_sub.add_parser("create")
    backup_sub.add_parser("list")
    restore = backup_sub.add_parser("restore")
    restore.add_argument("file")
    restore.add_argument("--dry-run", action="store_true")
    restore.add_argument("--yes", action="store_true")
    bundle = backup_sub.add_parser("bundle", help="Create an encrypted portable backup of your Personal Ops data")
    bundle.add_argument("--output", type=Path, help="Destination .popsbackup file outside the project")
    verify = backup_sub.add_parser("verify", help="Verify an encrypted portable backup")
    verify.add_argument("file", type=Path)
    recover = backup_sub.add_parser("recover", help="Recover an encrypted backup into a new data folder")
    recover.add_argument("file", type=Path)
    recover.add_argument("--into", type=Path, required=True, help="New data folder outside the project")
    export = subparsers.add_parser("export", help="Export structured non-secret application data")
    export.add_argument("--output")
    security = subparsers.add_parser("security", help="Run local security checks")
    security.add_argument("security_action", choices=("scan",))
    subparsers.add_parser("release-check", help="Run the non-mutating release verification workflow")
    subparsers.add_parser("version", help="Show the application version")


def run_operations_command(args: argparse.Namespace) -> int:
    try:
        if args.command == "version":
            from app.version import application_version
            print(application_version())
            return 0
        if args.command == "backup" and args.backup_action in {"verify", "recover"}:
            return _private_backup(args)
        settings = AppSettings.from_sources()
        if args.command == "doctor":
            return _doctor(settings, args.as_json)
        if args.command == "setup":
            return _setup(settings, args.setup_action)
        if args.command == "db":
            return _db(settings, args.db_action)
        if args.command == "backup":
            return _backup(settings, args)
        if args.command == "export":
            return _export(settings, args.output)
        if args.command == "security":
            return _security()
        if args.command == "release-check":
            return _release_check()
    except FileNotFoundError as exc:
        print(f"Configuration/not initialized: {exc}", file=sys.stderr)
        return 2
    except (ValueError, PermissionError) as exc:
        print(f"Validation error: {exc}", file=sys.stderr)
        return 3
    except (sqlite3.DatabaseError, RuntimeError, OSError) as exc:
        print(f"Database/operations error: {exc}", file=sys.stderr)
        return 5
    return 1


def _doctor(settings: AppSettings, as_json: bool) -> int:
    report = PreflightService(settings).run()
    if as_json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        print("Personal Ops — System Doctor\n")
        last = None
        symbols = {CheckStatus.OK: "[OK]", CheckStatus.WARNING: "[WARN]", CheckStatus.ERROR: "[ERROR]"}
        for item in report.checks:
            if item.component != last:
                if last is not None:
                    print()
                print(item.component)
                last = item.component
            print(f"{symbols[item.status]} {item.check}: {item.message}")
            if item.remediation:
                print(f"  Remediation: {item.remediation}")
        print(f"\nOverall: {report.overall.value}")
        if report.overall is CheckStatus.ERROR:
            print("Application repair is required before normal use.")
        elif report.overall is CheckStatus.WARNING:
            print("Ready for local offline use. External integrations require Phase 13 setup.")
        else:
            print("Ready for configured local use.")
    return 5 if report.overall is CheckStatus.ERROR else 0


def _setup(settings: AppSettings, action: str) -> int:
    if action == "status":
        return _doctor(settings, False)
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    settings.backup_directory.mkdir(parents=True, exist_ok=True)
    settings.log_directory.mkdir(parents=True, exist_ok=True)
    history = migrate_application_database(settings.database_path)
    print(f"Local structure initialized. Migration {history[-1].version:03d} current.")
    print("No provider authorization, credentials, or personal data were requested.")
    return 0


def _db(settings: AppSettings, action: str) -> int:
    if action == "migrate":
        if settings.database_path.is_file():
            backup = _backup_service(settings).create(label="pre_migration")
            print(f"Pre-migration backup: {backup.name}")
        history = migrate_application_database(settings.database_path)
        print(f"Migration {history[-1].version:03d} current.")
        return 0
    health = DatabaseService(settings.database_path).check()
    print(f"Schema: {health.current_version}/{health.expected_version}")
    print(f"Integrity: {health.integrity}")
    print(f"Foreign-key violations: {health.foreign_key_violations}")
    if action == "status":
        print(f"Database: {settings.database_path.name}")
        print(f"Size: {health.size_bytes} bytes")
    return 0 if health.ok and health.current_version == health.expected_version else 5


def _backup_service(settings: AppSettings) -> BackupService:
    return BackupService(settings.database_path, settings.backup_directory, keep_last=settings.backup_keep_last)


def _backup(settings: AppSettings, args: argparse.Namespace) -> int:
    if args.backup_action == "bundle":
        return _private_backup(args, settings)
    service = _backup_service(settings)
    if args.backup_action == "create":
        target = service.create()
        print(f"Backup created: {target.name}\nIntegrity check: passed")
    elif args.backup_action == "list":
        items = service.list()
        print("\n".join(item.name for item in items) if items else "No Personal Ops backups found.")
    else:
        source, pre_restore = service.restore(Path(args.file).resolve(), confirmed=args.yes, dry_run=args.dry_run)
        if args.dry_run:
            print(f"Restore dry run passed: {source.name}")
        else:
            print(f"Restored: {source.name}\nPre-restore backup: {pre_restore.name}\nIntegrity check: passed")
    return 0


def _backup_passphrase(*, confirm: bool) -> str:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            passphrase = getpass.getpass("Backup passphrase: ")
            if not passphrase:
                raise ValueError("Enter a backup passphrase.")
            if confirm and getpass.getpass("Confirm backup passphrase: ") != passphrase:
                raise ValueError("The passphrases do not match.")
    except (EOFError, getpass.GetPassWarning) as exc:
        raise ValueError("Run the backup command in a terminal that can hide passphrase input.") from exc
    return passphrase


def _private_backup(args: argparse.Namespace, settings: AppSettings | None = None) -> int:
    from app.operations.backup_paths import backup_sources, private_backup_directory
    from app.operations.backup_status import BackupStatusStore, backup_status_path
    from app.operations.private_backup import PrivateBackupService

    status_store = BackupStatusStore(backup_status_path()) if args.backup_action in {"bundle", "verify"} else None
    if settings is not None:
        service = PrivateBackupService(
            backup_sources(settings), private_backup_directory(), forbidden_root=PROJECT_ROOT, status_store=status_store,
        )
        passphrase = _backup_passphrase(confirm=True)
        target = service.create(passphrase, output=args.output)
        print(f"Encrypted backup created and verified: {target}")
        return 0

    service = PrivateBackupService({}, args.file.parent, forbidden_root=PROJECT_ROOT, status_store=status_store)
    passphrase = _backup_passphrase(confirm=False)
    if args.backup_action == "verify":
        components = service.verify(args.file, passphrase)
        print(f"Backup verification passed for {len(components)} files.")
    else:
        files = service.recover(args.file, passphrase, args.into)
        print(f"Recovered {len(files)} files into {args.into.resolve()}")
        print("Set PERSONAL_OPS_DATA_ROOT to that folder to open the recovered copy.")
    return 0


def _export(settings: AppSettings, output: str | None) -> int:
    destination = Path(output).resolve() if output else (PROJECT_ROOT / "exports" / "personal_ops_export.json").resolve()
    target = DatabaseService(settings.database_path).export_json(destination)
    print(f"Export created: {target.name}\nFormat: personal-ops-export v1")
    return 0


def _security() -> int:
    findings = scan_tracked_files(PROJECT_ROOT)
    ignored_failures = git_safety(PROJECT_ROOT)
    for item in findings:
        print(f"{item.path}:{item.line}: possible {item.kind}")
    for item in ignored_failures:
        print(f"Git ignore missing: {item}")
    if findings or ignored_failures:
        print("Security scan failed. This local heuristic does not replace a professional scanner.")
        return 3
    print("Security scan passed: no obvious tracked secrets; runtime paths are ignored.")
    return 0


def _release_check() -> int:
    with tempfile.TemporaryDirectory(prefix="personal-ops-release-") as temporary:
        clean_env = os.environ.copy()
        for name in ("DATABASE_PATH", "BACKUP_DIRECTORY", "LOG_DIRECTORY", "PERSONAL_OPS_OFFLINE"):
            clean_env.pop(name, None)
        clean_env["PYTHONDONTWRITEBYTECODE"] = "1"
        isolated_env = clean_env.copy()
        isolated_env.update({"DATABASE_PATH": str(Path(temporary) / "release.db"), "BACKUP_DIRECTORY": str(Path(temporary) / "backups"), "LOG_DIRECTORY": str(Path(temporary) / "logs"), "PERSONAL_OPS_OFFLINE": "true"})
        commands = [
            ([sys.executable, "-m", "pytest", "-q"], clean_env),
            ([sys.executable, "-m", "compileall", "-q", "app", "main.py", "tests"], clean_env),
            ([sys.executable, "-m", "pip", "check"], clean_env),
            (["git", "diff", "--check"], clean_env),
            ([sys.executable, "main.py", "security", "scan"], clean_env),
            ([sys.executable, "main.py", "setup", "init"], isolated_env),
            ([sys.executable, "main.py", "db", "check"], isolated_env),
            ([sys.executable, "main.py", "doctor", "--json"], isolated_env),
            ([sys.executable, "main.py", "check-once", "--sample", "--no-alerts"], isolated_env),
        ]
        for command, command_env in commands:
            print(f"[release-check] {' '.join(command)}")
            completed = subprocess.run(command, cwd=PROJECT_ROOT, env=command_env)
            if completed.returncode != 0:
                return completed.returncode
    print("Release check passed using isolated temporary state.")
    return 0


__all__ = ["OPERATIONS_COMMANDS", "register_operations_commands", "run_operations_command"]
