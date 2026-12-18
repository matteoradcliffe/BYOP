"""Private, editable routines and content, independent of scheduled activities."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from threading import RLock
from urllib.parse import urlsplit
from uuid import uuid4


PLATFORMS = ("Instagram", "Facebook", "TikTok", "Snapchat", "YouTube Shorts", "YouTube", "LinkedIn")
STATUSES = ("Idea", "Filming", "Editing", "Ready", "Posted")


def empty_library() -> dict:
    return {"version": 1, "sources": {}, "professional_profiles": {},
            "workouts": [], "skincare": [], "videos": [], "ideas": []}


def video_url(value: str) -> str:
    value = value.strip()
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme != "https" or parsed.username or parsed.password
                or parsed.port not in (None, 443)
                or host not in {"youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com"}):
            raise ValueError
    except ValueError:
        raise ValueError("Use an https:// YouTube video link.") from None
    if len(value) > 2000:
        raise ValueError("Keep the video link under 2,000 characters.")
    return value


def _text(value: object, label: str, limit: int, *, required: bool = True) -> str:
    value = str(value or "").strip()
    if (required and not value) or len(value) > limit:
        raise ValueError(f"Enter {label} {'between 1 and' if required else 'under'} {limit:,} characters.")
    return value


class PersonalLibrary:
    def __init__(self, path: Path):
        self.path = path
        self._lock = RLock()

    def read(self) -> tuple[dict, str]:
        with self._lock:
            raw = self.path.read_bytes() if self.path.exists() else b""
            data = json.loads(raw) if raw else empty_library()
            return data, hashlib.sha256(raw).hexdigest()

    def update(self, action: str, values: dict, revision: str) -> None:
        with self._lock:
            data, current = self.read()
            if revision != current:
                raise ValueError("This page changed. Copy your edits, then reload before saving.")
            if action == "routine":
                collection = values.get("collection")
                if collection not in ("workouts", "skincare"):
                    raise ValueError("Choose a valid routine.")
                item = self._find(data[collection], values.get("id"))
                title = _text(values.get("title"), "a routine title", 120)
                lines = _text(values.get("lines"), "routine details", 12000).splitlines()
                steps = [line.strip() for line in lines if line.strip()]
                if not steps or len(steps) > 80:
                    raise ValueError("Use between 1 and 80 steps, one per line.")
                item.update(title=title, steps=steps)
            elif action in ("idea", "video"):
                collection = "ideas" if action == "idea" else "videos"
                item_id = str(values.get("id") or "")
                item = self._find(data[collection], item_id) if item_id else {"id": uuid4().hex}
                title = _text(values.get("title"), "a title", 300)
                if action == "video":
                    item.update(title=title, url=video_url(str(values.get("url") or "")))
                else:
                    platforms = values.get("platforms", [])
                    if not isinstance(platforms, list) or not platforms or any(p not in PLATFORMS for p in platforms):
                        raise ValueError("Choose at least one supported platform.")
                    status = values.get("status", "Idea")
                    if status not in STATUSES:
                        raise ValueError("Choose a valid content status.")
                    item.update(title=title, platforms=list(dict.fromkeys(platforms)), status=status,
                                notes=_text(values.get("notes"), "notes", 5000, required=False))
                if not item_id:
                    data[collection].insert(0, item)
            elif action == "delete":
                collection = values.get("collection")
                if collection not in ("ideas", "videos"):
                    raise ValueError("Choose a content item to remove.")
                item = self._find(data[collection], values.get("id"))
                data[collection].remove(item)
            else:
                raise ValueError("Choose a valid change.")
            self._write(data)

    @staticmethod
    def _find(items: list[dict], item_id: object) -> dict:
        for item in items:
            if item["id"] == item_id:
                return item
        raise ValueError("That item no longer exists. Reload and try again.")

    def _write(self, data: dict) -> None:
        raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if len(raw) > 2_000_000:
            raise ValueError("Your library is full. Remove unused content before adding more.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            self.path.with_suffix(".json.bak").write_bytes(self.path.read_bytes())
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_bytes(raw)
        temporary.replace(self.path)
