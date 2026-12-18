"""External news provider adapters."""

from .base import NewsSource, SourceUnavailable
from .broad_news import BroadNewsSource
from .financial_news import FinancialNewsSource
from .rss_news import RSSNewsSource
from .sec_filings import SECFilingsSource

__all__ = [
    "NewsSource",
    "SourceUnavailable",
    "BroadNewsSource",
    "FinancialNewsSource",
    "RSSNewsSource",
    "SECFilingsSource",
]
