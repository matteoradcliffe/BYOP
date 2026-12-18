from __future__ import annotations

import argparse
import getpass
import ipaddress
import logging
import os
from pathlib import Path
import re

import uvicorn

from app.application.bootstrap import create_command_service
from app.core.config import AppSettings, PROJECT_ROOT
from app.core.envfile import resolve_external_env_file
from app.core.logging import configure_logging
from app.web import (
    DashboardAuthConfig,
    DashboardRuntime,
    create_dashboard_app,
    initialize_dashboard_authentication,
)
from app.web.sample import create_sample_dashboard_runtime


DASHBOARD_COMMANDS = frozenset({"dashboard"})
LOGGER = logging.getLogger(__name__)


def register_dashboard_command(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "dashboard", help="Run the private localhost Personal Ops dashboard"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Use synthetic providers and an isolated temporary database",
    )
    actions = parser.add_subparsers(dest="dashboard_action")
    auth = actions.add_parser("auth", help="Configure local dashboard authentication")
    auth_actions = auth.add_subparsers(dest="dashboard_auth_action", required=True)
    auth_init = auth_actions.add_parser(
        "init", help="Privately set a password and generate a session secret"
    )
    auth_init.add_argument(
        "--env-file",
        type=Path,
        help="Existing external env file (defaults to PERSONAL_OPS_ENV_FILE)",
    )


def run_dashboard_command(args: argparse.Namespace) -> int:
    if getattr(args, "dashboard_action", None) == "auth":
        return _run_auth_init(args)
    host = str(args.host).strip()
    if not host:
        raise ValueError("Dashboard host cannot be empty")
    if not 1 <= args.port <= 65535:
        raise ValueError("Dashboard port must be from 1 to 65535")
    loopback = _is_loopback(host)
    if not loopback:
        LOGGER.warning(
            "Dashboard host %s is not loopback. Personal data may be exposed to the network.",
            host,
        )
    if args.sample:
        runtime = create_sample_dashboard_runtime()
        auth = DashboardAuthConfig.sample()
        configure_logging("INFO")
    else:
        settings = AppSettings.from_sources()
        configure_logging(settings)
        auth = DashboardAuthConfig.from_environment()
        runtime = DashboardRuntime(
            create_command_service(app_settings=settings), settings
        )
    allowed = ("127.0.0.1", "localhost", "testserver", host)
    phone_access = None
    if not args.sample:
        phone_host = os.getenv("DASHBOARD_PHONE_HOST", "").strip().lower()
        phone_login = os.getenv("DASHBOARD_PHONE_LOGIN", "").strip()
        if phone_host or phone_login:
            if host != "127.0.0.1" or not phone_login or not re.fullmatch(
                r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net", phone_host
            ):
                raise ValueError("Phone access requires a Tailscale hostname and owner login with the dashboard on 127.0.0.1.")
            allowed += (phone_host,)
            phone_access = (phone_host, phone_login)
    app = create_dashboard_app(
        runtime, auth, allowed_hosts=tuple(dict.fromkeys(allowed)), phone_access=phone_access
    )
    LOGGER.info("Personal Ops: http://%s:%s", host, args.port)
    try:
        proxy_options = {"proxy_headers": True, "forwarded_allow_ips": "127.0.0.1"} if phone_access else {}
        uvicorn.run(app, host=host, port=args.port, log_level="info", **proxy_options)
    finally:
        runtime.close()
    return 0


def _run_auth_init(args: argparse.Namespace) -> int:
    configured = args.env_file or os.getenv("PERSONAL_OPS_ENV_FILE", "").strip()
    if not configured:
        raise ValueError(
            "Set PERSONAL_OPS_ENV_FILE or pass --env-file with an external local path"
        )
    env_file = resolve_external_env_file(configured, PROJECT_ROOT)

    password = getpass.getpass("Dashboard password: ")
    confirmation = getpass.getpass("Confirm dashboard password: ")
    if not hmac_compare(password, confirmation):
        raise ValueError("Dashboard password confirmation did not match")
    initialize_dashboard_authentication(env_file, password)
    print("Dashboard authentication configured in the external local env file.")
    print("A new session secret was generated and stored without being displayed.")
    return 0


def hmac_compare(left: str, right: str) -> bool:
    """Compare private prompt values without data-dependent early exit."""
    import hmac

    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _is_loopback(host: str) -> bool:
    if host.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


__all__ = [
    "DASHBOARD_COMMANDS",
    "register_dashboard_command",
    "run_dashboard_command",
]
