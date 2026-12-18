from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import requests

from ..config import NewsSettings, WatchItem
from ..models import Article
from .base import NewsSource, SourceUnavailable


LOGGER = logging.getLogger(__name__)

CIKS = {
    "VTI": "0000036405",
    "MSFT": "0000789019",
    "NVDA": "0001045810",
    "SPCX": "0001181412",
}

IMPORTANT_FORMS = {"8-K", "10-K", "10-Q", "13D", "13D/A", "13G", "13G/A", "S-1"}


class SECFilingsSource(NewsSource):
    name = "SEC EDGAR"
    submissions_url = "https://data.sec.gov/submissions/CIK{cik}.json"

    def __init__(self, settings: NewsSettings, watchlist: list[WatchItem]) -> None:
        self.timeout = settings.request_timeout_seconds
        self.user_agent = settings.sec_user_agent
        self.watchlist = watchlist
        self.session = requests.Session()

    def fetch(self) -> list[Article]:
        cutoff = datetime.now(UTC) - timedelta(days=3)
        articles: list[Article] = []
        errors: list[str] = []
        for item in self.watchlist:
            cik = CIKS.get(item.symbol)
            if not cik:
                continue
            try:
                response = self.session.get(
                    self.submissions_url.format(cik=cik),
                    headers={
                        "User-Agent": self.user_agent,
                        "Accept-Encoding": "gzip, deflate",
                    },
                    timeout=self.timeout,
                )
                if response.status_code == 429:
                    raise SourceUnavailable("SEC EDGAR rate limit reached")
                response.raise_for_status()
                recent = response.json()["filings"]["recent"]
                for index, form in enumerate(recent["form"]):
                    if form not in IMPORTANT_FORMS:
                        continue
                    filed_at = datetime.fromisoformat(recent["filingDate"][index]).replace(
                        tzinfo=UTC
                    )
                    if filed_at < cutoff:
                        continue
                    accession = recent["accessionNumber"][index]
                    accession_path = accession.replace("-", "")
                    primary_document = recent["primaryDocument"][index]
                    url = (
                        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                        f"{accession_path}/{primary_document}"
                    )
                    articles.append(
                        Article(
                            headline=f"{item.name} files {form} with the SEC",
                            source=self.name,
                            url=url,
                            published_at=filed_at,
                            description=(
                                f"An official {form} filing was submitted for {item.name}. "
                                "Review the filing for the company's complete disclosure."
                            ),
                            related_tickers=[item.symbol],
                            category="company",
                        )
                    )
            except (
                requests.RequestException,
                ValueError,
                KeyError,
                IndexError,
                SourceUnavailable,
            ) as exc:
                errors.append(f"{item.symbol}: {exc}")
                LOGGER.warning("SEC filing lookup unavailable (%s): %s", item.symbol, exc)
        if not articles and errors:
            raise SourceUnavailable("; ".join(errors))
        return articles
