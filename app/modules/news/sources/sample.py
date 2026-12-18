from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..models import Article
from .base import NewsSource


class SampleNewsSource(NewsSource):
    """Deterministic data for setup checks; never used by continuous monitoring."""

    name = "Sample data"

    def fetch(self) -> list[Article]:
        now = datetime.now(UTC)
        return [
            Article(
                headline="Nvidia announces major energy-efficient data center partnership",
                source="Sample Financial News",
                url="https://example.com/news/nvidia-data-center-partnership?utm_source=test",
                published_at=now - timedelta(minutes=25),
                description=(
                    "Nvidia announced a large partnership to deploy energy-efficient AI "
                    "infrastructure in several new data centers. The companies said the first "
                    "systems are expected to enter service next year."
                ),
                related_tickers=["NVDA"],
            ),
            Article(
                headline="Major data-center partnership announced by Nvidia",
                source="Sample Technology Wire",
                url="https://example.org/technology/nvidia-partnership",
                published_at=now - timedelta(minutes=10),
                description=(
                    "A second publication covered Nvidia's announced AI data-center "
                    "partnership and its planned energy-efficiency targets."
                ),
                related_tickers=["NVDA"],
            ),
            Article(
                headline="Federal Reserve releases latest interest-rate decision",
                source="Sample Central Bank Desk",
                url="https://example.net/economy/federal-reserve-rate-decision",
                published_at=now - timedelta(hours=1),
                description=(
                    "The Federal Reserve announced its latest policy-rate decision after a "
                    "scheduled meeting. Officials said future decisions will remain dependent "
                    "on inflation and labor-market data."
                ),
            ),
            Article(
                headline="SpaceX launches new science mission",
                source="Sample Space News",
                url="https://example.edu/space/spacex-science-mission",
                published_at=now - timedelta(hours=2),
                description=(
                    "SpaceX launched a science payload into orbit and reported a successful "
                    "deployment. The mission expands the company's commercial launch record."
                ),
            ),
        ]
