from __future__ import annotations

import re


_URL = re.compile(
    r"(?i)(?:\b(?:https?|ftp)://|(?<!\w)www\.)[^\s<>()\[\]{}]+"
)
_ACTIVE_SCHEME = re.compile(
    r"(?i)\b(?:javascript|data|file|mailto):[^\s<>()\[\]{}]+"
)
_SECRET_ASSIGNMENT = re.compile(
    r"(?ix)\b("
    r"(?:access|refresh|id)[_-]?token|token|api[_-]?key|"
    r"client[_-]?secret|secret|password|passcode|"
    r"verification[\s_-]?code|one[\s_-]?time[\s_-]?code|otp"
    r")\b(\s*(?:=|:)\s*|\s+is\s+)([^\s,;]+)"
)
_DIRECT_CODE = re.compile(
    r"(?ix)\b(verification[\s_-]?code|one[\s_-]?time[\s_-]?code|"
    r"otp|passcode)\b\s+(\d{4,10})\b"
)
_REVERSED_CODE = re.compile(
    r"(?ix)\b\d{4,10}\s+is\s+(?:your\s+|the\s+)?"
    r"(verification[\s_-]?code|one[\s_-]?time[\s_-]?code|otp|passcode)\b"
)
_HIGH_ENTROPY_VALUE = re.compile(
    r"\b(?=[A-Za-z0-9_-]{32,}\b)(?=[A-Za-z0-9_-]*[A-Za-z])"
    r"(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]+\b"
)


def sanitize_retained_text(value: object, *, limit: int) -> str:
    """Return bounded inert text suitable for sensitive local persistence.

    Inbound message text is untrusted. Retained metadata may describe that a link or
    sensitive value existed, but never stores an active URL or obvious credential-like
    value. The transient source value remains available to deterministic processing
    only for the duration of the explicit synchronization call.
    """

    if not isinstance(value, str):
        raise ValueError("retained email text must be text")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("retained email text limit must be positive")
    cleaned = "".join(character if character >= " " else " " for character in value)
    cleaned = _URL.sub("[link removed]", cleaned)
    cleaned = _ACTIVE_SCHEME.sub("[link removed]", cleaned)
    cleaned = _SECRET_ASSIGNMENT.sub(
        lambda match: f"{match.group(1)}=[sensitive value removed]",
        cleaned,
    )
    cleaned = _DIRECT_CODE.sub(
        lambda match: f"{match.group(1)}=[sensitive value removed]",
        cleaned,
    )
    cleaned = _REVERSED_CODE.sub(
        lambda match: f"{match.group(1)}=[sensitive value removed]",
        cleaned,
    )
    cleaned = _HIGH_ENTROPY_VALUE.sub("[sensitive value removed]", cleaned)
    return " ".join(cleaned.split()).strip()[:limit]


__all__ = ["sanitize_retained_text"]
