from __future__ import annotations

import time
from urllib.parse import urlsplit

import requests

from app.core.urls import is_safe_public_url


def is_discord_webhook_url(url: str) -> bool:
    if not is_safe_public_url(url):
        return False
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    valid_host = (
        host == "discord.com"
        or host.endswith(".discord.com")
        or host == "discordapp.com"
    )
    return (
        parsed.scheme == "https"
        and valid_host
        and parsed.path.startswith("/api/webhooks/")
    )


class DiscordWebhookClient:
    """Secret-safe Discord webhook transport reusable by any module."""

    def __init__(self, webhook_url: str, timeout: float = 15.0) -> None:
        self.webhook_url = webhook_url.strip()
        self.timeout = timeout
        self.session = requests.Session()

    @property
    def configured(self) -> bool:
        return bool(self.webhook_url)

    def send_message(self, content: str) -> bool:
        if not content.strip():
            raise ValueError("Discord message cannot be empty")
        if not is_discord_webhook_url(self.webhook_url):
            raise ValueError(
                "DISCORD_WEBHOOK_URL is missing or is not a valid Discord webhook URL"
            )
        for chunk in self._split_message(content):
            response = self._post_chunk(chunk)
            if response.status_code == 429:
                try:
                    retry_after = min(float(response.json().get("retry_after", 1)), 10)
                except (ValueError, TypeError):
                    retry_after = 1
                time.sleep(retry_after)
                response = self._post_chunk(chunk)
            if not response.ok:
                raise RuntimeError(f"Discord returned HTTP {response.status_code}")
        return True

    def _post_chunk(self, chunk: str) -> requests.Response:
        try:
            return self.session.post(
                self.webhook_url,
                json={"content": chunk, "allowed_mentions": {"parse": []}},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"Discord request failed ({type(exc).__name__})") from exc

    @staticmethod
    def _split_message(content: str) -> list[str]:
        chunks: list[str] = []
        remaining = content.strip()
        while remaining:
            if len(remaining) <= 2000:
                chunks.append(remaining)
                break
            split_at = remaining.rfind("\n", 0, 1950)
            if split_at < 500:
                split_at = 1950
            chunks.append(remaining[:split_at].rstrip())
            remaining = remaining[split_at:].lstrip()
        return chunks
