from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_MODULE_ENABLEMENT = {
    "news": True,
    "career": False,
    "school": False,
    "email": False,
    "knowledge": False,
    "intelligence": False,
    "shpe": False,
    "fitness": False,
    "calendar": False,
}


def external_path(variable: str) -> Path | None:
    """Return an absolute owner-local path outside the source checkout."""
    value = os.getenv(variable, "").strip()
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{variable} must be an absolute path")
    path = path.resolve()
    if path.is_relative_to(PROJECT_ROOT):
        raise ValueError(f"{variable} must point outside the repository")
    return path


def config_file(name: str) -> Path:
    """Find local configuration first, with bundled defaults for a fresh clone."""
    bundled = PROJECT_ROOT / "config" / name
    directory = external_path("PERSONAL_OPS_CONFIG_DIR")
    if directory is not None:
        custom = directory / name
        if custom.is_file():
            return custom
    return bundled


def configured_data_root() -> Path | None:
    """Return the opt-in root for a separate set of application records."""
    value = os.getenv("PERSONAL_OPS_DATA_ROOT", "").strip()
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("PERSONAL_OPS_DATA_ROOT must be an absolute path")
    return path


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML mapping and reject ambiguous top-level values."""
    with path.open("r", encoding="utf-8") as handle:
        value = yaml.safe_load(handle) or {}
    if not isinstance(value, dict):
        raise ValueError(f"Configuration must be a mapping: {path}")
    return value


@dataclass(slots=True)
class AppSettings:
    """Settings shared by the application runtime and all enabled modules."""

    timezone: str = "America/Los_Angeles"
    database_path: Path = field(
        default_factory=lambda: PROJECT_ROOT / "data" / "personal_ops.db"
    )
    log_level: str = "INFO"
    offline: bool = False
    backup_directory: Path = field(
        default_factory=lambda: PROJECT_ROOT / "backups"
    )
    backup_keep_last: int = 10
    log_directory: Path = field(default_factory=lambda: PROJECT_ROOT / "logs")
    log_max_bytes: int = 2_000_000
    log_backup_count: int = 3
    modules: dict[str, bool] = field(
        default_factory=lambda: dict(DEFAULT_MODULE_ENABLEMENT)
    )
    owner_discord_id: str = field(default="", repr=False)
    shpe_discord_reads_public: bool = False
    shpe_personal_calendar_sync_enabled: bool = False
    calendar_provider: str = "google"
    calendar_selected_calendars: tuple[str, ...] = ()
    google_calendar_credentials_path: Path = field(
        default_factory=lambda: PROJECT_ROOT
        / "secrets"
        / "google_calendar_credentials.json",
        repr=False,
    )
    google_calendar_token_path: Path = field(
        default_factory=lambda: PROJECT_ROOT
        / "tokens"
        / "google_calendar_token.json",
        repr=False,
    )
    email_provider: str = "gmail"
    gmail_credentials_path: Path = field(
        default_factory=lambda: PROJECT_ROOT
        / "secrets"
        / "gmail_credentials.json",
        repr=False,
    )
    gmail_token_path: Path = field(
        default_factory=lambda: PROJECT_ROOT / "tokens" / "gmail_token.json",
        repr=False,
    )

    def __post_init__(self) -> None:
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone: {self.timezone}") from exc
        self.log_level = self.log_level.upper()
        if self.log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL")
        if self.calendar_provider not in {"google", "sample"}:
            raise ValueError(f"Unsupported Calendar provider: {self.calendar_provider}")
        if self.email_provider not in {"gmail", "sample"}:
            raise ValueError(f"Unsupported Email provider: {self.email_provider}")
        if not 1 <= self.backup_keep_last <= 100:
            raise ValueError("operations.backups.keep_last must be from 1 to 100")
        if not 65_536 <= self.log_max_bytes <= 100_000_000:
            raise ValueError("operations.logging.max_bytes must be from 65536 to 100000000")
        if not 1 <= self.log_backup_count <= 20:
            raise ValueError("operations.logging.backup_count must be from 1 to 20")
        for name, enabled in self.modules.items():
            if name not in DEFAULT_MODULE_ENABLEMENT or not isinstance(enabled, bool):
                raise ValueError(f"Unknown or invalid module setting: {name}")

    def module_enabled(self, name: str) -> bool:
        return bool(self.modules.get(name, False))

    @classmethod
    def from_sources(
        cls,
        *,
        env_file: Path | None = None,
        settings_file: Path | None = None,
    ) -> "AppSettings":
        load_application_environment(env_file)
        raw = load_yaml(settings_file or config_file("settings.yaml"))
        app = raw.get("app", {})
        if not isinstance(app, dict):
            raise ValueError("The 'app' settings section must be a mapping")
        raw_modules = raw.get("modules", {})
        if not isinstance(raw_modules, dict):
            raise ValueError("The 'modules' settings section must be a mapping")
        raw_shpe = raw.get("shpe", {})
        if not isinstance(raw_shpe, dict):
            raise ValueError("The 'shpe' settings section must be a mapping")
        raw_calendar = raw.get("calendar", {})
        if not isinstance(raw_calendar, dict):
            raise ValueError("The 'calendar' settings section must be a mapping")
        raw_google = raw_calendar.get("google", {})
        if not isinstance(raw_google, dict):
            raise ValueError("The 'calendar.google' settings section must be a mapping")
        raw_email = raw.get("email", {})
        if not isinstance(raw_email, dict):
            raise ValueError("The 'email' settings section must be a mapping")
        raw_gmail = raw_email.get("gmail", {})
        if not isinstance(raw_gmail, dict):
            raise ValueError("The 'email.gmail' settings section must be a mapping")
        raw_operations = raw.get("operations", {})
        if not isinstance(raw_operations, dict):
            raise ValueError("The 'operations' settings section must be a mapping")
        raw_backups = raw_operations.get("backups", {})
        raw_logging = raw_operations.get("logging", {})
        if not isinstance(raw_backups, dict) or not isinstance(raw_logging, dict):
            raise ValueError("operations.backups and operations.logging must be mappings")

        timezone = os.getenv(
            "TIMEZONE", str(app.get("timezone", "America/Los_Angeles"))
        ).strip()
        log_level = os.getenv("LOG_LEVEL", str(app.get("log_level", "INFO"))).strip()
        raw_database_path = Path(
            os.getenv("DATABASE_PATH", str(app.get("database_path", "data/personal_ops.db")))
        )
        offline = _parse_bool(
            os.getenv("PERSONAL_OPS_OFFLINE", str(app.get("offline", False))),
            "PERSONAL_OPS_OFFLINE",
        )
        backup_directory = _project_path(
            os.getenv("BACKUP_DIRECTORY", "").strip()
            or raw_backups.get("directory", "backups"),
            "BACKUP_DIRECTORY",
        )
        backup_keep_last = _bounded_int(
            os.getenv("BACKUP_KEEP_LAST", raw_backups.get("keep_last", 10)),
            "BACKUP_KEEP_LAST", 1, 100,
        )
        log_directory = _project_path(
            os.getenv("LOG_DIRECTORY", "").strip()
            or raw_logging.get("directory", "logs"),
            "LOG_DIRECTORY",
        )
        log_max_bytes = _bounded_int(
            os.getenv("LOG_MAX_BYTES", raw_logging.get("max_bytes", 2_000_000)),
            "LOG_MAX_BYTES", 65_536, 100_000_000,
        )
        log_backup_count = _bounded_int(
            os.getenv("LOG_BACKUP_COUNT", raw_logging.get("backup_count", 3)),
            "LOG_BACKUP_COUNT", 1, 20,
        )
        data_root = configured_data_root()
        if data_root is None:
            database_path = (
                raw_database_path
                if raw_database_path.is_absolute()
                else PROJECT_ROOT / raw_database_path
            )
        else:
            database_path = data_root / "data" / "personal_ops.db"
            backup_directory = data_root / "private" / "backups"
            log_directory = data_root / "private" / "logs"
        if not timezone:
            raise ValueError("TIMEZONE cannot be empty")
        modules = {
            name: _module_enabled(raw_modules, name, default)
            for name, default in DEFAULT_MODULE_ENABLEMENT.items()
        }
        for name in modules:
            override = os.getenv(f"{name.upper()}_ENABLED")
            if override is not None:
                modules[name] = _parse_bool(override, f"{name.upper()}_ENABLED")

        owner_discord_id = os.getenv("PERSONAL_OPS_OWNER_DISCORD_ID", "").strip()
        if owner_discord_id and (
            not owner_discord_id.isdecimal() or int(owner_discord_id) <= 0
        ):
            raise ValueError("PERSONAL_OPS_OWNER_DISCORD_ID must be a positive integer")
        configured_public_reads = raw_shpe.get("discord_reads_public", False)
        if not isinstance(configured_public_reads, bool):
            raise ValueError("shpe.discord_reads_public must be true or false")
        public_reads_override = os.getenv("SHPE_DISCORD_READS_PUBLIC")
        shpe_discord_reads_public = (
            _parse_bool(public_reads_override, "SHPE_DISCORD_READS_PUBLIC")
            if public_reads_override is not None
            else configured_public_reads
        )
        configured_calendar_sync = raw_shpe.get("personal_calendar_sync_enabled", False)
        if not isinstance(configured_calendar_sync, bool):
            raise ValueError("shpe.personal_calendar_sync_enabled must be true or false")
        calendar_sync_override = os.getenv("SHPE_PERSONAL_CALENDAR_SYNC_ENABLED")
        shpe_personal_calendar_sync_enabled = (
            _parse_bool(
                calendar_sync_override, "SHPE_PERSONAL_CALENDAR_SYNC_ENABLED"
            )
            if calendar_sync_override is not None
            else configured_calendar_sync
        )
        calendar_provider = str(raw_calendar.get("provider", "google")).strip().casefold()
        if not calendar_provider:
            raise ValueError("calendar.provider cannot be empty")
        calendar_selected_calendars = _calendar_ids(
            raw_calendar.get("selected_calendars", [])
        )
        configured_credentials_path = raw_google.get(
            "credentials_path",
            raw_calendar.get(
                "credentials_path", "secrets/google_calendar_credentials.json"
            ),
        )
        credentials_path = _project_path(
            os.getenv("GOOGLE_CALENDAR_CREDENTIALS_PATH", "").strip()
            or configured_credentials_path,
            "GOOGLE_CALENDAR_CREDENTIALS_PATH",
        )
        configured_token_path = raw_google.get(
            "token_path",
            raw_calendar.get("token_path", "tokens/google_calendar_token.json"),
        )
        token_path = _project_path(
            os.getenv("GOOGLE_CALENDAR_TOKEN_PATH", "").strip()
            or configured_token_path,
            "GOOGLE_CALENDAR_TOKEN_PATH",
        )
        email_provider = str(raw_email.get("provider", "gmail")).strip().casefold()
        if not email_provider:
            raise ValueError("email.provider cannot be empty")
        configured_gmail_credentials_path = raw_gmail.get(
            "credentials_path", "secrets/gmail_credentials.json"
        )
        gmail_credentials_path = _project_path(
            os.getenv("GMAIL_CREDENTIALS_PATH", "").strip()
            or configured_gmail_credentials_path,
            "GMAIL_CREDENTIALS_PATH",
        )
        configured_gmail_token_path = raw_gmail.get(
            "token_path", "tokens/gmail_token.json"
        )
        gmail_token_path = _project_path(
            os.getenv("GMAIL_TOKEN_PATH", "").strip()
            or configured_gmail_token_path,
            "GMAIL_TOKEN_PATH",
        )
        return cls(
            timezone=timezone,
            database_path=database_path,
            log_level=(log_level or "INFO").upper(),
            offline=offline,
            backup_directory=backup_directory,
            backup_keep_last=backup_keep_last,
            log_directory=log_directory,
            log_max_bytes=log_max_bytes,
            log_backup_count=log_backup_count,
            modules=modules,
            owner_discord_id=owner_discord_id,
            shpe_discord_reads_public=shpe_discord_reads_public,
            shpe_personal_calendar_sync_enabled=shpe_personal_calendar_sync_enabled,
            calendar_provider=calendar_provider,
            calendar_selected_calendars=calendar_selected_calendars,
            google_calendar_credentials_path=credentials_path,
            google_calendar_token_path=token_path,
            email_provider=email_provider,
            gmail_credentials_path=gmail_credentials_path,
            gmail_token_path=gmail_token_path,
        )


def _module_enabled(
    raw_modules: dict[str, Any], name: str, default: bool
) -> bool:
    value = raw_modules.get(name, default)
    if isinstance(value, dict):
        value = value.get("enabled", default)
    if not isinstance(value, bool):
        raise ValueError(f"modules.{name} must be true/false or an enabled mapping")
    return value


def _parse_bool(value: str, name: str) -> bool:
    normalized = value.strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false")


def _calendar_ids(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("calendar.selected_calendars must be a list")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(
                "calendar.selected_calendars entries must be non-empty strings"
            )
        calendar_id = item.strip()
        if calendar_id not in normalized:
            normalized.append(calendar_id)
    return tuple(normalized)


def _project_path(value: object, field_name: str) -> Path:
    if not isinstance(value, (str, os.PathLike)):
        raise ValueError(f"{field_name} must be a filesystem path")
    raw = str(value).strip()
    if not raw:
        raise ValueError(f"{field_name} cannot be empty")
    path = Path(raw)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _bounded_int(value: object, name: str, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if isinstance(value, bool) or not minimum <= parsed <= maximum:
        raise ValueError(f"{name} must be from {minimum} to {maximum}")
    return parsed


def _environment_file(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit
    configured = os.getenv("PERSONAL_OPS_ENV_FILE", "").strip()
    if not configured:
        return PROJECT_ROOT / ".env"
    path = Path(configured).expanduser()
    if not path.is_absolute():
        raise ValueError("PERSONAL_OPS_ENV_FILE must be an absolute path")
    if not path.is_file():
        raise ValueError("PERSONAL_OPS_ENV_FILE does not exist or is not a file")
    return path


def load_application_environment(explicit: Path | None = None) -> Path:
    """Load the selected application env file and return its resolved selection."""
    resolved = _environment_file(explicit)
    load_dotenv(resolved)
    return resolved
