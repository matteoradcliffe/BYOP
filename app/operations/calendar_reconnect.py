from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

from app.core.config import AppSettings, PROJECT_ROOT
from app.core.envfile import resolve_external_env_file, update_env_values
from app.integrations.calendar.google import GoogleCalendarAuthenticator, GoogleCalendarReader


def _desktop_client(path: Path) -> bytes:
    with path.open("rb") as source:
        data = source.read(65_537)
    try:
        document = json.loads(data) if len(data) <= 65_536 else None
    except (ValueError, UnicodeDecodeError):
        document = None
    client = document.get("installed") if isinstance(document, dict) else None
    if (
        not isinstance(client, dict)
        or not isinstance(client.get("client_id"), str)
        or not client["client_id"].endswith(".apps.googleusercontent.com")
        or not isinstance(client.get("client_secret"), str)
        or not client["client_secret"].strip()
        or client.get("token_uri") != "https://oauth2.googleapis.com/token"
        or client.get("auth_uri") not in {
            "https://accounts.google.com/o/oauth2/auth", "https://accounts.google.com/o/oauth2/v2/auth",
        }
    ):
        raise ValueError("Choose the Desktop app credentials JSON downloaded from Google Cloud.")
    return data


def connect_personal_calendar(source: Path, settings: AppSettings, env: Path) -> None:
    """Verify a new read grant before switching the local Calendar configuration."""
    env_file = resolve_external_env_file(env, PROJECT_ROOT)
    data = _desktop_client(source)
    token_dir = settings.google_calendar_token_path.resolve().parent
    if token_dir.is_relative_to(PROJECT_ROOT) or any(part.casefold().startswith("onedrive") for part in token_dir.parts):
        raise ValueError("Set the Calendar token directory to an owner-private location outside OneDrive and Git first.")

    identifier = uuid4().hex
    credentials_dir = env_file.parent / "calendar-clients"
    credentials_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    credentials = credentials_dir / f"personal-{identifier}.json"
    # Existing academic tools look for their own grant beside the read token.
    token = token_dir / f"calendar-personal-{identifier}.json"
    descriptor = os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)

        authenticator = GoogleCalendarAuthenticator(credentials, token)
        if not authenticator.authorize().authorized:
            raise ValueError("Google did not finish granting Calendar access.")
        calendars = GoogleCalendarReader(authenticator, settings.timezone).list_calendars()
        available = {calendar.id for calendar in calendars}
        if any(calendar.primary for calendar in calendars):
            available.add("primary")
        if not available or set(settings.calendar_selected_calendars) - available:
            raise ValueError("The new Google connection could not see every configured Calendar. Check the account and API setup.")
    except BaseException:
        token.unlink(missing_ok=True)
        credentials.unlink(missing_ok=True)
        raise

    update_env_values(env_file, {
        "GOOGLE_CALENDAR_CREDENTIALS_PATH": json.dumps(credentials.as_posix(), ensure_ascii=False),
        "GOOGLE_CALENDAR_TOKEN_PATH": json.dumps(token.as_posix(), ensure_ascii=False),
    })
