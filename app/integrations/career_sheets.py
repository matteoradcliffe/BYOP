"""Google Sheets transport for the explicitly configured career tracker only."""
from __future__ import annotations

import json
import importlib
import os
from pathlib import Path
import tempfile
from urllib.parse import quote

SCOPES = ("https://www.googleapis.com/auth/spreadsheets",)


def save_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".sheets-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def authorize(client_path: Path, token_path: Path) -> None:
    InstalledAppFlow = importlib.import_module("google_auth_oauthlib.flow").InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(
        str(client_path), SCOPES, autogenerate_code_verifier=True,
    )
    credentials = flow.run_local_server(
        host="127.0.0.1", port=0, open_browser=True, timeout_seconds=300,
        authorization_prompt_message="Google Sheets authorization opened in your browser.",
        success_message="Personal Ops Sheets authorization complete. You can close this tab.",
    )
    save_json(token_path, json.loads(credentials.to_json()))


class GoogleCareerSheet:
    def __init__(self, config: dict):
        Credentials = importlib.import_module("google.oauth2.credentials").Credentials
        AuthorizedSession = importlib.import_module("google.auth.transport.requests").AuthorizedSession
        Request = importlib.import_module("google.auth.transport.requests").Request
        token_path = Path(config["token_path"])
        if not token_path.is_file():
            raise RuntimeError("Google Sheets authorization is required")
        credentials = Credentials.from_authorized_user_file(str(token_path))
        if not credentials.has_scopes(SCOPES):
            raise RuntimeError("Google Sheets read/write authorization is required")
        if not credentials.valid:
            credentials.refresh(Request())
            save_json(token_path, json.loads(credentials.to_json()))
        self.session = AuthorizedSession(credentials)
        self.base = "https://sheets.googleapis.com/v4/spreadsheets/" + quote(config["spreadsheet_id"], safe="")
        self.tab = "'" + config["worksheet"].replace("'", "''") + "'"

    def read(self) -> list[list[str]]:
        response = self.session.get(
            self.base + "/values/" + quote(self.tab + "!A1:AZ2000", safe=""),
            params={"valueRenderOption": "FORMATTED_VALUE"}, timeout=30,
        )
        self._check(response)
        return response.json().get("values", [])

    def write(self, cells: list[tuple[int, int, str]]) -> None:
        if not cells:
            return
        response = self.session.get(
            self.base + "/values/" + quote(self.tab + "!A1:AZ2000", safe=""),
            params={"valueRenderOption": "FORMULA"}, timeout=30,
        )
        self._check(response)
        formulas = response.json().get("values", [])
        for row, column, _ in cells:
            if row <= len(formulas) and column < len(formulas[row - 1]):
                if str(formulas[row - 1][column]).startswith("="):
                    raise ValueError("A target cell contains a formula; sync paused without overwriting it")
        data = []
        for row, column, value in cells:
            name = ""
            n = column + 1
            while n:
                n, remainder = divmod(n - 1, 26)
                name = chr(65 + remainder) + name
            data.append({"range": f"{self.tab}!{name}{row}", "values": [[value]]})
        response = self.session.post(
            self.base + "/values:batchUpdate",
            json={"valueInputOption": "RAW", "data": data}, timeout=30,
        )
        self._check(response)

    @staticmethod
    def _check(response) -> None:
        if response.status_code >= 400:
            # Google payloads can include private document data; retain only safe codes.
            try:
                error = response.json().get("error", {})
                reason = error.get("status", "UNKNOWN")
                details = error.get("details", [])
                disabled = any(x.get("reason") == "SERVICE_DISABLED" for x in details)
            except (ValueError, AttributeError, TypeError):
                reason, disabled = "UNKNOWN", False
            if disabled:
                raise RuntimeError("Enable the Google Sheets API in your Google Cloud project")
            raise RuntimeError(f"Google Sheets request failed: HTTP {response.status_code} ({reason})")
