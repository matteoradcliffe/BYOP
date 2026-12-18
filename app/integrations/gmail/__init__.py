"""Strictly read-only Gmail adapter and deterministic offline sample."""

from .google import (
    GOOGLE_GMAIL_READONLY_SCOPES,
    GoogleGmailAuthenticator,
    GoogleGmailReader,
)
from .sample import SampleEmailAuthenticator, SampleEmailReader, SampleGmailReader

__all__ = [
    "GOOGLE_GMAIL_READONLY_SCOPES",
    "GoogleGmailAuthenticator",
    "GoogleGmailReader",
    "SampleEmailAuthenticator",
    "SampleEmailReader",
    "SampleGmailReader",
]
