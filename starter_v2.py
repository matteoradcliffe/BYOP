"""Launch the Personal Ops dashboard with starter-owned local storage."""
from __future__ import annotations

import argparse
import getpass
from pathlib import Path
import os
from tempfile import TemporaryDirectory

from dotenv import dotenv_values
import uvicorn

from app.application.bootstrap import create_command_service
from app.core.config import AppSettings, DEFAULT_MODULE_ENABLEMENT, PROJECT_ROOT
from app.web import DashboardAuthConfig, DashboardRuntime, create_dashboard_app
from app.web.auth import initialize_dashboard_authentication
from app.web.sample import create_sample_dashboard_runtime


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Personal Ops locally")
    parser.add_argument("action", choices=("setup", "run", "demo"))
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".personal-ops-base-v2")
    parser.add_argument("--timezone", default="UTC", help="IANA time zone for the local dashboard")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be from 1 to 65535")

    if args.action == "demo":
        with TemporaryDirectory(prefix="personal-ops-demo-") as temporary:
            os.environ["PERSONAL_OPS_DATA_ROOT"] = temporary
            runtime = create_sample_dashboard_runtime()
            serve(runtime, DashboardAuthConfig.sample(), args.port)
        return

    data = args.data_dir.expanduser().resolve()
    if data.is_relative_to(PROJECT_ROOT):
        parser.error("choose a data directory outside the repository")
    env_file = data / "dashboard.env"
    if args.action == "setup":
        if env_file.exists() and dotenv_values(env_file).get("DASHBOARD_PASSWORD_HASH"):
            print("Local dashboard authentication is already configured.")
            return
        password = getpass.getpass("Dashboard password (at least 10 characters): ")
        if len(password) < 10:
            parser.error("the password must contain at least 10 characters")
        if password != getpass.getpass("Confirm dashboard password: "):
            parser.error("the passwords do not match")
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        env_file.touch(mode=0o600, exist_ok=True)
        initialize_dashboard_authentication(env_file, password)
        print("Local dashboard authentication configured.")
        return

    if not env_file.is_file():
        parser.error("run python starter_v2.py setup first")
    auth = dotenv_values(env_file)
    os.environ["PERSONAL_OPS_DATA_ROOT"] = str(data)
    os.environ["PERSONAL_OPS_ENV_FILE"] = str(env_file)
    settings = AppSettings(
        timezone=args.timezone,
        database_path=data / "data" / "personal_ops.db",
        backup_directory=data / "private" / "backups",
        log_directory=data / "private" / "logs",
        offline=True,
        modules={name: False for name in DEFAULT_MODULE_ENABLEMENT},
        calendar_provider="sample",
        email_provider="sample",
    )
    auth_config = DashboardAuthConfig(
        password_hash=auth.get("DASHBOARD_PASSWORD_HASH") or "",
        session_secret=auth.get("DASHBOARD_SESSION_SECRET") or "",
    )
    runtime = DashboardRuntime(create_command_service(app_settings=settings), settings)
    serve(runtime, auth_config, args.port)


def serve(runtime: DashboardRuntime, auth: DashboardAuthConfig, port: int) -> None:
    try:
        uvicorn.run(create_dashboard_app(runtime, auth), host="127.0.0.1", port=port)
    finally:
        runtime.close()


if __name__ == "__main__":
    main()
