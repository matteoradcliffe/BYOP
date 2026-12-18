"""Optional Sheets synchronization owned by the running Discord process."""
import asyncio
import json
import logging
import os
from pathlib import Path

from app.application.career_sheet_sync import CareerSheetSync
from app.core.config import AppSettings
from app.integrations.career_sheets import GoogleCareerSheet, save_json

LOGGER = logging.getLogger(__name__)


def sheet_status_text():
    configured = os.getenv("CAREER_SHEETS_CONFIG")
    if not configured:
        return ""
    try:
        config = json.loads(Path(configured).read_text(encoding="utf-8"))
        if not config.get("enabled"):
            return "Google Sheets sync: setup is not complete yet."
        status = json.loads(Path(config["status_path"]).read_text(encoding="utf-8"))
        if status.get("error"):
            return "Google Sheets sync needs attention; your existing applications are still available."
        if status.get("conflicts"):
            return f"Google Sheets sync: {len(status['conflicts'])} conflict(s) need review. Both versions have been preserved."
        return "Google Sheets: two-way sync every 5 minutes while the bot runs. Last successful sync: " + status["last_sync"]
    except (OSError, ValueError, KeyError):
        return "Google Sheets sync: no successful sync recorded yet."


async def run_sheet_worker(service):
    configured = os.getenv("CAREER_SHEETS_CONFIG")
    if not configured or service is None:
        return
    settings = AppSettings.from_sources()
    if settings.offline:
        return
    while True:
        config = None
        try:
            config = json.loads(Path(configured).read_text(encoding="utf-8"))
            if config.get("enabled"):
                def sync():
                    return CareerSheetSync(service, GoogleCareerSheet(config), config, settings).run()
                result = await asyncio.to_thread(sync)
                LOGGER.info("Application sheet sync: %d updated, %d conflicts", result["updated"], len(result["conflicts"]))
        except Exception as exc:
            LOGGER.warning("Application sheet sync failed (%s)", type(exc).__name__)
            if config is not None:
                save_json(Path(config["status_path"]), {"error": type(exc).__name__, "message": "Sync needs attention; run the local sync command for details."})
        await asyncio.sleep(max(300, int((config or {}).get("interval_seconds", 300))))
