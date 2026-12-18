from __future__ import annotations

from datetime import UTC, datetime, timedelta

import requests

from ..config import NewsSettings, WatchItem
from ..models import Article
from .base import NewsSource, SourceUnavailable


class FinancialNewsSource(NewsSource):
    name = "Finnhub"
    base_url = "https://finnhub.io/api/v1"

    def __init__(self, settings: NewsSettings, watchlist: list[WatchItem]) -> None:
        self.api_key = settings.financial_news_api_key
        self.timeout = settings.request_timeout_seconds
        self.watchlist = watchlist
        self.session = requests.Session()

    def fetch(self) -> list[Article]:
        if not self.api_key:
            raise SourceUnavailable("FINANCIAL_NEWS_API_KEY is not configured")
        today = datetime.now(UTC).date()
        start = today - timedelta(days=2)
        results: list[Article] = []
        # SpaceX is privately held; SPCX is retained as a topic alias, never sent
        # to a market-news API as if it were a public ticker.
        symbols = [
            item.symbol for item in self.watchlist
            if item.symbol not in {"BTC-USD", "SPCX"}
        ]
        try:
            for symbol in symbols:
                response = self.session.get(
                    f"{self.base_url}/company-news",
                    params={
                        "symbol": symbol,
                        "from": start.isoformat(),
                        "to": today.isoformat(),
                        "token": self.api_key,
                    },
                    timeout=self.timeout,
                )
                self._raise_for_status(response)
                for item in response.json():
                    if not item.get("headline") or not item.get("url"):
                        continue
                    results.append(
                        Article(
                            headline=item["headline"],
                            source=item.get("source") or self.name,
                            url=item["url"],
                            published_at=datetime.fromtimestamp(item["datetime"], UTC),
                            description=item.get("summary") or "",
                            related_tickers=[symbol],
                        )
                    )
            response = self.session.get(
                f"{self.base_url}/news",
                params={"category": "crypto", "token": self.api_key},
                timeout=self.timeout,
            )
            self._raise_for_status(response)
            for item in response.json():
                if not item.get("headline") or not item.get("url"):
                    continue
                results.append(
                    Article(
                        headline=item["headline"],
                        source=item.get("source") or self.name,
                        url=item["url"],
                        published_at=datetime.fromtimestamp(item["datetime"], UTC),
                        description=item.get("summary") or "",
                        related_tickers=["BTC-USD"],
                    )
                )
        except requests.RequestException as exc:
            raise SourceUnavailable(
                f"Finnhub request failed ({type(exc).__name__})"
            ) from exc
        except (ValueError, TypeError, KeyError) as exc:
            raise SourceUnavailable(
                f"Finnhub returned invalid data ({type(exc).__name__})"
            ) from exc
        return results

    @staticmethod
    def _raise_for_status(response: requests.Response) -> None:
        if response.status_code == 429:
            raise SourceUnavailable("Finnhub rate limit reached")
        if not response.ok:
            raise SourceUnavailable(f"Finnhub returned HTTP {response.status_code}")
