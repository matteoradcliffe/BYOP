from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import AppSettings, PROJECT_ROOT, load_yaml


@dataclass(frozen=True, slots=True)
class WatchItem:
    symbol: str
    name: str
    group: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Topic:
    name: str
    keywords: tuple[str, ...]
    category: str = "world"


@dataclass(slots=True)
class NewsSettings:
    discord_webhook_url: str = ""
    financial_news_api_key: str = ""
    broad_news_api_key: str = ""
    openai_api_key: str = ""
    # News classification is a short summarization task; use the least-cost
    # capable model by default and allow the private env file to override it.
    openai_model: str = "gpt-5.6-luna"
    max_ai_analyses_per_cycle: int = 8
    poll_interval_minutes: int = 10
    timezone: str = "America/Los_Angeles"
    database_path: Path = field(
        default_factory=lambda: PROJECT_ROOT / "data" / "personal_ops.db"
    )
    sec_user_agent: str = "Personal Ops"
    request_timeout_seconds: float = 15.0
    log_level: str = "INFO"
    digest_hour: int = 8
    digest_minute: int = 0
    offline: bool = False
    log_directory: Path = field(default_factory=lambda: PROJECT_ROOT / "logs")
    log_max_bytes: int = 2_000_000
    log_backup_count: int = 3

    @classmethod
    def from_env(
        cls,
        env_file: Path | None = None,
        settings_file: Path | None = None,
    ) -> "NewsSettings":
        resolved_settings = settings_file or PROJECT_ROOT / "config" / "settings.yaml"
        app = AppSettings.from_sources(
            env_file=env_file, settings_file=resolved_settings
        )
        raw = load_yaml(resolved_settings)
        news = raw.get("news", {})
        if not isinstance(news, dict):
            raise ValueError("The 'news' settings section must be a mapping")

        interval = int(
            os.getenv(
                "POLL_INTERVAL_MINUTES",
                str(news.get("poll_interval_minutes", 10)),
            )
        )
        timeout = float(
            os.getenv(
                "REQUEST_TIMEOUT_SECONDS",
                str(news.get("request_timeout_seconds", 15)),
            )
        )
        max_ai_analyses = int(os.getenv("MAX_AI_ANALYSES_PER_CYCLE", "8"))
        if max_ai_analyses < 0:
            raise ValueError("MAX_AI_ANALYSES_PER_CYCLE must not be negative")
        digest_hour = int(news.get("digest_hour", 8))
        digest_minute = int(news.get("digest_minute", 0))
        if interval < 1:
            raise ValueError("POLL_INTERVAL_MINUTES must be at least 1")
        if timeout <= 0:
            raise ValueError("REQUEST_TIMEOUT_SECONDS must be positive")
        if not 0 <= digest_hour <= 23 or not 0 <= digest_minute <= 59:
            raise ValueError("Digest time must be a valid 24-hour time")

        return cls(
            discord_webhook_url=os.getenv("DISCORD_WEBHOOK_URL", "").strip(),
            financial_news_api_key=os.getenv("FINANCIAL_NEWS_API_KEY", "").strip(),
            broad_news_api_key=os.getenv("BROAD_NEWS_API_KEY", "").strip(),
            openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
            openai_model=os.getenv("OPENAI_MODEL", "gpt-5.6-luna").strip() or "gpt-5.6-luna",
            max_ai_analyses_per_cycle=max_ai_analyses,
            poll_interval_minutes=interval,
            timezone=app.timezone,
            database_path=app.database_path,
            sec_user_agent=os.getenv(
                "SEC_USER_AGENT", "Personal Ops"
            ).strip(),
            request_timeout_seconds=timeout,
            log_level=app.log_level,
            digest_hour=digest_hour,
            digest_minute=digest_minute,
            offline=app.offline,
            log_directory=app.log_directory,
            log_max_bytes=app.log_max_bytes,
            log_backup_count=app.log_backup_count,
        )


# Compatibility alias for code migrating from the original news-only repository.
Settings = NewsSettings


def load_watchlist(path: Path | None = None) -> list[WatchItem]:
    config_path = path or PROJECT_ROOT / "config" / "watchlist.yaml"
    raw = load_yaml(config_path)
    items: list[WatchItem] = []
    for group in ("current_investments", "interested_investments"):
        for item in raw.get(group, []):
            items.append(
                WatchItem(
                    symbol=str(item["symbol"]).upper(),
                    name=str(item["name"]),
                    group=group,
                    aliases=tuple(str(alias) for alias in item.get("aliases", [])),
                )
            )
    return items


def load_topics(path: Path | None = None) -> list[Topic]:
    config_path = path or PROJECT_ROOT / "config" / "topics.yaml"
    raw = load_yaml(config_path)
    return [
        Topic(
            name=str(item["name"]),
            keywords=tuple(str(keyword).lower() for keyword in item.get("keywords", [])),
            category=str(item.get("category", "world")),
        )
        for item in raw.get("topics", [])
    ]
