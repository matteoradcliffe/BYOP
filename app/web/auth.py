from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from threading import Lock

from app.core.envfile import update_env_values


PASSWORD_SCHEME = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 240_000
_LOGIN_FAILURE_LIMIT = 5
_LOGIN_FAILURE_WINDOW_SECONDS = 120
_LOGIN_COOLDOWN_SECONDS = 15


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    if not isinstance(password, str) or len(password) < 10:
        raise ValueError("Dashboard password must contain at least 10 characters")
    resolved_salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), resolved_salt, PASSWORD_ITERATIONS
    )
    return "$".join(
        (
            PASSWORD_SCHEME,
            str(PASSWORD_ITERATIONS),
            _encode(resolved_salt),
            _encode(digest),
        )
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, raw_iterations, raw_salt, raw_digest = stored.split("$", 3)
        iterations = int(raw_iterations)
        salt = _decode(raw_salt)
        expected = _decode(raw_digest)
    except (TypeError, ValueError):
        return False
    if scheme != PASSWORD_SCHEME or not 100_000 <= iterations <= 2_000_000:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def initialize_dashboard_authentication(env_file: Path, password: str) -> None:
    """Write a password hash and generated session secret to an external env file."""
    resolved = env_file.expanduser().resolve()
    if not resolved.is_absolute() or not resolved.is_file():
        raise ValueError("Dashboard auth setup requires an existing absolute env file")
    values = {
        "DASHBOARD_PASSWORD_HASH": hash_password(password),
        "DASHBOARD_SESSION_SECRET": secrets.token_urlsafe(48),
    }
    update_env_values(resolved, values)


@dataclass(frozen=True, slots=True)
class DashboardSession:
    expires_at: int
    csrf_token: str


class DashboardLoginCooldown:
    """Guard the single owner password shared by desktop and phone sign-ins."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = Lock()
        self._failures = 0
        self._failure_window_end = 0.0
        self._cooldown_end = 0.0

    def attempt(
        self, password: str, password_matches: Callable[[str], bool],
    ) -> tuple[bool, int | None]:
        with self._lock:
            now = self._clock()
            if now < self._cooldown_end:
                return False, ceil(self._cooldown_end - now)
            if now >= self._failure_window_end:
                self._failures = 0

            if password_matches(password):
                self._failures = 0
                return True, None

            if self._failures == 0:
                self._failure_window_end = now + _LOGIN_FAILURE_WINDOW_SECONDS
            self._failures += 1
            if self._failures == _LOGIN_FAILURE_LIMIT:
                self._cooldown_end = self._clock() + _LOGIN_COOLDOWN_SECONDS
                self._failures = 0
                return False, _LOGIN_COOLDOWN_SECONDS
            return False, None


@dataclass(frozen=True, slots=True)
class DashboardAuthConfig:
    password_hash: str = field(repr=False)
    session_secret: str = field(repr=False)
    session_ttl_seconds: int = 8 * 60 * 60
    secure_cookie: bool = False
    session_cookie: str = "mops_session"
    login_csrf_cookie: str = "mops_login_csrf"

    def __post_init__(self) -> None:
        if not self.password_hash.startswith(f"{PASSWORD_SCHEME}$"):
            raise ValueError("DASHBOARD_PASSWORD_HASH must use the documented PBKDF2 format")
        if len(self.session_secret) < 32:
            raise ValueError("DASHBOARD_SESSION_SECRET must contain at least 32 characters")
        if not 300 <= self.session_ttl_seconds <= 7 * 24 * 60 * 60:
            raise ValueError("Dashboard session TTL must be between 5 minutes and 7 days")

    @classmethod
    def from_environment(cls) -> "DashboardAuthConfig":
        password_hash_value = os.getenv("DASHBOARD_PASSWORD_HASH", "").strip()
        session_secret = os.getenv("DASHBOARD_SESSION_SECRET", "").strip()
        if not password_hash_value or not session_secret:
            raise ValueError(
                "Dashboard authentication is not configured. Set DASHBOARD_PASSWORD_HASH "
                "and DASHBOARD_SESSION_SECRET, or use dashboard --sample."
            )
        ttl = int(os.getenv("DASHBOARD_SESSION_TTL_SECONDS", str(8 * 60 * 60)))
        return cls(password_hash_value, session_secret, ttl)

    @classmethod
    def sample(cls, password: str = "sample-only-password") -> "DashboardAuthConfig":
        return cls(hash_password(password), secrets.token_urlsafe(36), 60 * 60)

    def issue_session(self, *, now: int | None = None) -> str:
        issued_at = int(time.time() if now is None else now)
        payload = {
            "exp": issued_at + self.session_ttl_seconds,
            "csrf": secrets.token_urlsafe(24),
            "owner": True,
        }
        encoded = _encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return f"{encoded}.{self._sign(encoded)}"

    def issue_login_token(self, *, now: int | None = None) -> str:
        """Issue a short-lived, signed token for the unauthenticated login form."""
        issued_at = int(time.time() if now is None else now)
        payload = {
            "iat": issued_at,
            "nonce": secrets.token_urlsafe(24),
            "purpose": "dashboard-login",
        }
        encoded = _encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return f"{encoded}.{self._sign(encoded)}"

    def login_token_is_valid(self, token: str | None, *, now: int | None = None) -> bool:
        if not token or not token.isascii() or "." not in token:
            return False
        encoded, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature, self._sign(encoded)):
            return False
        try:
            payload = json.loads(_decode(encoded))
            issued_at = int(payload["iat"])
            nonce = str(payload["nonce"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return False
        current = int(time.time() if now is None else now)
        return (
            payload.get("purpose") == "dashboard-login"
            and len(nonce) >= 20
            and current - 600 <= issued_at <= current + 30
        )

    def read_session(self, token: str | None, *, now: int | None = None) -> DashboardSession | None:
        if not token or "." not in token:
            return None
        encoded, signature = token.rsplit(".", 1)
        if not hmac.compare_digest(signature, self._sign(encoded)):
            return None
        try:
            payload = json.loads(_decode(encoded))
            expires_at = int(payload["exp"])
            csrf = str(payload["csrf"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None
        current = int(time.time() if now is None else now)
        if expires_at <= current or expires_at > current + self.session_ttl_seconds + 60:
            return None
        if payload.get("owner") is not True or len(csrf) < 20:
            return None
        return DashboardSession(expires_at, csrf)

    def password_matches(self, password: str) -> bool:
        return verify_password(password, self.password_hash)

    def _sign(self, value: str) -> str:
        return _encode(
            hmac.new(
                self.session_secret.encode("utf-8"), value.encode("ascii"), hashlib.sha256
            ).digest()
        )


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


__all__ = [
    "DashboardAuthConfig",
    "DashboardLoginCooldown",
    "DashboardSession",
    "hash_password",
    "initialize_dashboard_authentication",
    "verify_password",
]
