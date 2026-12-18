from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path

from app.application.migrations import APPLICATION_MIGRATIONS
from app.core.config import AppSettings
from app.operations.database import DatabaseService
from app.version import application_version


class CheckStatus(StrEnum):
    OK = "OK"
    WARNING = "WARNING"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class CheckResult:
    component: str
    check: str
    status: CheckStatus
    message: str
    remediation: str = ""


@dataclass(frozen=True, slots=True)
class PreflightReport:
    version: str
    checks: tuple[CheckResult, ...]

    @property
    def overall(self) -> CheckStatus:
        statuses = {item.status for item in self.checks}
        return CheckStatus.ERROR if CheckStatus.ERROR in statuses else CheckStatus.WARNING if CheckStatus.WARNING in statuses else CheckStatus.OK

    def as_dict(self) -> dict[str, object]:
        return {"application": "Personal Ops", "version": self.version, "overall": self.overall.value, "checks": [{**asdict(item), "status": item.status.value} for item in self.checks]}


class PreflightService:
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings

    def run(self) -> PreflightReport:
        checks: list[CheckResult] = []
        checks.append(CheckResult("Core", "Configuration", CheckStatus.OK, "Configuration valid"))
        checks.append(CheckResult("Core", "Timezone", CheckStatus.OK, f"Timezone valid ({self.settings.timezone})"))
        database = self.settings.database_path
        try:
            database.parent.mkdir(parents=True, exist_ok=True)
            probe = database.parent / ".personal_ops_write_probe"
            probe.write_text("ok", encoding="ascii")
            probe.unlink()
            checks.append(CheckResult("Core", "Runtime directory", CheckStatus.OK, "Database directory writable"))
        except OSError:
            checks.append(CheckResult("Core", "Runtime directory", CheckStatus.ERROR, "Database directory is not writable", "Choose a writable DATABASE_PATH."))
        if database.is_file():
            try:
                health = DatabaseService(database).check()
                status = CheckStatus.OK if health.ok and health.current_version == health.expected_version else CheckStatus.ERROR
                checks.append(CheckResult("Core", "Database", status, f"Integrity {health.integrity}; migration {health.current_version}/{health.expected_version}", "Run 'python main.py db check' and restore a verified backup if needed." if status is CheckStatus.ERROR else ""))
            except (OSError, RuntimeError) as exc:
                checks.append(CheckResult("Core", "Database", CheckStatus.ERROR, str(exc), "Check DATABASE_PATH and file permissions."))
        else:
            checks.append(CheckResult("Core", "Database", CheckStatus.WARNING, "Database has not been initialized", "Run 'python main.py setup init'."))
        checks.extend(self._integration_checks())
        for name, enabled in self.settings.modules.items():
            checks.append(CheckResult("Modules", name, CheckStatus.OK if enabled else CheckStatus.WARNING, "Enabled" if enabled else "Disabled by configuration"))
        return PreflightReport(application_version(), tuple(checks))

    def _integration_checks(self) -> list[CheckResult]:
        values: list[CheckResult] = []
        if self.settings.offline:
            values.append(CheckResult("Integrations", "Offline mode", CheckStatus.OK, "External transports disabled"))
        for name, enabled, credential, token in (
            ("Google Calendar", self.settings.module_enabled("calendar"), self.settings.google_calendar_credentials_path, self.settings.google_calendar_token_path),
            ("Gmail", self.settings.module_enabled("email"), self.settings.gmail_credentials_path, self.settings.gmail_token_path),
        ):
            if not enabled:
                values.append(CheckResult("Integrations", name, CheckStatus.WARNING, "Module disabled"))
            elif self.settings.offline:
                values.append(CheckResult("Integrations", name, CheckStatus.WARNING, "Unavailable while offline mode is enabled"))
            elif not credential.is_file():
                values.append(CheckResult("Integrations", name, CheckStatus.WARNING, "Configuration missing", f"Complete {name} setup in Phase 13."))
            elif not token.is_file():
                values.append(CheckResult("Integrations", name, CheckStatus.WARNING, "Configured but not authorized", f"Authorize {name} read-only in Phase 13."))
            else:
                values.append(CheckResult("Integrations", name, CheckStatus.OK, "Configured and authorized"))
        values.append(self._discord_check())
        financial_news = bool(os.getenv("FINANCIAL_NEWS_API_KEY", "").strip())
        broad_news = bool(os.getenv("BROAD_NEWS_API_KEY", "").strip())
        configured_news = [
            label
            for label, enabled in (("Finnhub", financial_news), ("NewsAPI", broad_news))
            if enabled
        ]
        values.append(CheckResult(
            "Integrations",
            "News APIs",
            CheckStatus.OK if configured_news else CheckStatus.WARNING,
            f"{', '.join(configured_news)} configured"
            if configured_news
            else "Optional API keys not configured; RSS/SEC remain available",
        ))
        dashboard = bool(os.getenv("DASHBOARD_PASSWORD_HASH", "").strip() and os.getenv("DASHBOARD_SESSION_SECRET", "").strip())
        values.append(CheckResult("Integrations", "Dashboard auth", CheckStatus.OK if dashboard else CheckStatus.WARNING, "Configured" if dashboard else "Configuration missing", "Generate a local password hash and session secret in Phase 13." if not dashboard else ""))
        return values

    @staticmethod
    def _discord_check() -> CheckResult:
        token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
        owner = os.getenv("PERSONAL_OPS_OWNER_DISCORD_ID", "").strip()
        guild = os.getenv("DISCORD_GUILD_ID", "").strip()
        if not token:
            return CheckResult(
                "Integrations",
                "Discord",
                CheckStatus.WARNING,
                "Not configured",
                "Run 'python main.py discord-bot configure' after creating the Discord application.",
            )
        if not owner or not owner.isdecimal() or int(owner) <= 0:
            return CheckResult(
                "Integrations",
                "Discord",
                CheckStatus.WARNING,
                "Incomplete local configuration: owner user ID missing or invalid",
                "Configure the positive numeric owner Discord user ID locally.",
            )
        if guild and (not guild.isdecimal() or int(guild) <= 0):
            return CheckResult(
                "Integrations",
                "Discord",
                CheckStatus.WARNING,
                "Incomplete local configuration: guild ID invalid",
                "Use a positive numeric Discord guild ID or leave it blank for global sync.",
            )
        return CheckResult(
            "Integrations",
            "Discord",
            CheckStatus.OK,
            "Configured locally; live connection not verified",
        )
