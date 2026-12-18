from __future__ import annotations

import json
import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


SECRET_KEYS = frozenset({"authorization", "api_key", "apikey", "client_secret", "access_token", "refresh_token", "token", "password", "security_code", "mfa_code", "discord_token", "webhook_url"})
SECRET_PATTERN = re.compile(r"(?i)\b(authorization|api[_-]?key|client[_-]?secret|access[_-]?token|refresh[_-]?token|password|discord[_-]?token|mfa[_-]?code|security[_-]?code)\b\s*[:=]\s*([^\s,;]+)")
BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+\-/]+=*")
WEBHOOK_PATTERN = re.compile(r"https://(?:discord(?:app)?\.com)/api/webhooks/[^\s]+", re.I)


def redact(value):
    if isinstance(value, dict):
        return {str(key): "[REDACTED]" if str(key).casefold() in SECRET_KEYS else redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return type(value)(redact(item) for item in value) if not isinstance(value, set) else {redact(item) for item in value}
    if not isinstance(value, str):
        return value
    text = BEARER_PATTERN.sub("Bearer [REDACTED]", value)
    text = WEBHOOK_PATTERN.sub("https://discord.com/api/webhooks/[REDACTED]", text)
    text = SECRET_PATTERN.sub(lambda match: f"{match.group(1)}=[REDACTED]", text)
    try:
        parts = urlsplit(text)
        if parts.scheme and parts.netloc and parts.query:
            query = [(key, "[REDACTED]" if key.casefold() in SECRET_KEYS else item) for key, item in parse_qsl(parts.query, keep_blank_values=True)]
            text = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    except ValueError:
        pass
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.msg))
        if record.args:
            record.args = tuple(redact(item) for item in record.args) if isinstance(record.args, tuple) else redact(record.args)
        return True


class StructuredFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        event = redact(record.getMessage())
        document = {"timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"), "level": record.levelname, "component": record.name, "event": event}
        if record.exc_info:
            document["exception"] = redact(record.exc_info[0].__name__)
        return json.dumps(document, ensure_ascii=False)


def configure_logging(level, *, log_directory: Path | None = None, max_bytes: int = 2_000_000, backup_count: int = 3) -> None:
    if not isinstance(level, str):
        settings = level
        level = settings.log_level
        log_directory = getattr(settings, "log_directory", log_directory)
        max_bytes = getattr(settings, "log_max_bytes", max_bytes)
        backup_count = getattr(settings, "log_backup_count", backup_count)
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    formatter = StructuredFormatter()
    redactor = RedactingFilter()
    if not root.handlers:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        console.addFilter(redactor)
        root.addHandler(console)
    for handler in root.handlers:
        handler.addFilter(redactor)
    if log_directory is not None:
        directory = Path(log_directory)
        directory.mkdir(parents=True, exist_ok=True)
        target = (directory / "personal_ops.log").resolve()
        if not any(isinstance(item, RotatingFileHandler) and Path(item.baseFilename).resolve() == target for item in root.handlers):
            file_handler = RotatingFileHandler(target, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
            file_handler.setFormatter(formatter)
            file_handler.addFilter(redactor)
            root.addHandler(file_handler)


__all__ = ["RedactingFilter", "StructuredFormatter", "configure_logging", "redact"]
