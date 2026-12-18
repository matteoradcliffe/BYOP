from __future__ import annotations

import json
import logging
import re

from .config import NewsSettings, Topic, WatchItem
from .models import Analysis, Article, Story, clean_text


LOGGER = logging.getLogger(__name__)

MEANINGFUL_TERMS = {
    "acquires",
    "acquisition",
    "agreement",
    "announces",
    "attack",
    "bankruptcy",
    "breach",
    "cuts rates",
    "data breach",
    "earnings",
    "emergency",
    "explosion",
    "filing",
    "forecast",
    "guidance",
    "hack",
    "invasion",
    "investigation",
    "launches",
    "merger",
    "partnership",
    "rate decision",
    "raises rates",
    "recall",
    "regulation",
    "reports",
    "restriction",
    "sanction",
    "tariff",
    "vulnerability",
}

MAJOR_TERMS = {
    "breaking",
    "ceasefire",
    "default",
    "major cyberattack",
    "market crash",
    "nuclear attack",
    "rate decision",
    "state of emergency",
    "war declared",
    "zero-day",
}

HIGH_IMPACT_TOPICS = {
    "Federal Reserve decisions",
    "Israel and Palestine",
    "Russia and Ukraine",
    "Taiwan",
    "Cybersecurity and data breaches",
}


class ArticleAnalyzer:
    def __init__(
        self,
        settings: NewsSettings,
        watchlist: list[WatchItem],
        topics: list[Topic],
    ) -> None:
        self.settings = settings
        self.watchlist = watchlist
        self.topics = topics
        self._ai_analyses_this_cycle = 0

    def begin_cycle(self) -> None:
        """Reset the per-poll AI budget; local scoring remains unlimited."""
        self._ai_analyses_this_cycle = 0

    def tag(self, article: Article) -> Article:
        text = f"{article.headline} {article.description}".lower()
        tickers = set(article.related_tickers)
        topics = set(article.related_topics)

        for item in self.watchlist:
            terms = [item.symbol, item.name, *item.aliases]
            if any(self._contains_term(text, term) for term in terms):
                tickers.add(item.symbol)

        matched_topic_objects: list[Topic] = []
        for topic in self.topics:
            if any(self._contains_term(text, keyword) for keyword in topic.keywords):
                topics.add(topic.name)
                matched_topic_objects.append(topic)

        article.related_tickers = sorted(tickers)
        article.related_topics = sorted(topics)
        article.category = self._choose_category(article, matched_topic_objects)
        return article

    def analyze(self, story: Story) -> Analysis:
        primary = self.tag(story.primary)
        for article in story.articles:
            self.tag(article)
        tickers = sorted(
            {ticker for article in story.articles for ticker in article.related_tickers}
        )
        topics = sorted(
            {topic for article in story.articles for topic in article.related_topics}
        )

        fallback = self._fallback_analysis(primary, tickers, topics)
        if (
            not self.settings.openai_api_key
            or not (tickers or topics)
            or self._ai_analyses_this_cycle >= self.settings.max_ai_analyses_per_cycle
        ):
            return fallback
        try:
            self._ai_analyses_this_cycle += 1
            return self._openai_analysis(story, fallback)
        except Exception as exc:  # External AI access must never stop collection.
            LOGGER.warning("OpenAI analysis unavailable; using local analysis: %s", exc)
            return fallback

    def _fallback_analysis(
        self, article: Article, tickers: list[str], topics: list[str]
    ) -> Analysis:
        text = re.sub(r"[-–—]", " ", f"{article.headline} {article.description}".lower())
        meaningful_hits = sum(term in text for term in MEANINGFUL_TERMS)
        major_hits = sum(term in text for term in MAJOR_TERMS)

        importance = 1
        if tickers or topics:
            importance = 2
        if meaningful_hits:
            importance += 1
        if len(tickers) + len(topics) >= 2:
            importance += 1
        if major_hits or any(topic in HIGH_IMPACT_TOPICS for topic in topics):
            importance += 1
        if not article.description.strip():
            importance = min(importance, 3)
        importance = max(1, min(5, importance))

        summary = self._fallback_summary(article)
        why = self._why_it_matters(tickers, topics, article.category)
        return Analysis(
            category=article.category,
            importance=importance,
            summary=summary,
            why_matters=why,
            related_tickers=tickers,
            related_topics=topics,
            relevant=bool(tickers or topics),
        )

    def _openai_analysis(self, story: Story, fallback: Analysis) -> Analysis:
        from openai import OpenAI

        primary = story.primary
        sources = "\n".join(
            f"- {article.source}: {article.headline}. {article.description[:1200]}"
            for article in story.articles[:3]
        )
        prompt = f"""
Analyze this collected news coverage for a private research digest.

Coverage:
{sources}

Known matches:
- Tickers: {', '.join(fallback.related_tickers) or 'none'}
- Topics: {', '.join(fallback.related_topics) or 'none'}
- Local category estimate: {fallback.category}

Return only a JSON object with these keys:
"relevant" (boolean), "category" (company, market, geopolitical, technology,
cybersecurity, or other), "importance" (integer 1-5), "summary" (1-2 concise
sentences), and "why_matters" (1 concise sentence).

Write for a busy student: use plain language, no HTML, no Markdown links, and
keep summary under 280 characters. Lead with what happened and omit hype,
technical jargon, and unsupported detail.

Use 4 only for an important development deserving an immediate alert and 5 only
for a major breaking development with significant likely consequences. Judge the
development, not keyword presence. Be factual and calm, identify reported or
uncertain claims as such, and never give buy/sell advice. Do not add facts that
are absent from the supplied coverage.
""".strip()
        client = OpenAI(api_key=self.settings.openai_api_key, timeout=20.0)
        response = client.responses.create(
            model=self.settings.openai_model,
            input=prompt,
            max_output_tokens=500,
        )
        payload = self._parse_json(response.output_text)
        category = str(payload.get("category", fallback.category)).lower()
        if fallback.category == "possible-investment":
            category = fallback.category
        importance = int(payload.get("importance", fallback.importance))
        if not primary.description.strip():
            importance = min(importance, 3)
        return Analysis(
            category=category,
            importance=importance,
            summary=clean_text(str(payload.get("summary", fallback.summary))).strip(),
            why_matters=clean_text(str(payload.get("why_matters", fallback.why_matters))).strip(),
            related_tickers=fallback.related_tickers,
            related_topics=fallback.related_topics,
            relevant=bool(payload.get("relevant", fallback.relevant)),
        )

    @staticmethod
    def _parse_json(value: str) -> dict[str, object]:
        cleaned = value.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.I)
        result = json.loads(cleaned)
        if not isinstance(result, dict):
            raise ValueError("OpenAI response was not a JSON object")
        return result

    @staticmethod
    def _contains_term(text: str, term: str) -> bool:
        term = re.sub(r"[-–—]+", " ", term.strip().lower())
        text = re.sub(r"[-–—]+", " ", text)
        if not term:
            return False
        return bool(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text))

    def _choose_category(self, article: Article, matched_topics: list[Topic]) -> str:
        topic_categories = {topic.category for topic in matched_topics}
        interested = {
            item.symbol
            for item in self.watchlist
            if item.group == "interested_investments"
        }
        if set(article.related_tickers) & interested:
            return "possible-investment"
        if "cybersecurity" in topic_categories:
            return "cybersecurity"
        if "geopolitical" in topic_categories:
            return "geopolitical"
        if "technology" in topic_categories:
            return "technology"
        if article.related_tickers:
            return "company"
        if "market" in topic_categories:
            return "market"
        return "other"

    @staticmethod
    def _fallback_summary(article: Article) -> str:
        description = clean_text(article.description)
        if description:
            sentences = re.split(r"(?<=[.!?])\s+", description)
            summary = " ".join(sentences[:2]).strip()
            if summary and summary[-1] not in ".!?":
                summary += "."
            if len(summary) > 280:
                summary = summary[:278].rsplit(" ", 1)[0].rstrip() + "…"
            return summary
        return (
            f"{article.headline}. {article.source} provided the headline but no "
            "additional description; review the original report for details."
        )

    @staticmethod
    def _why_it_matters(tickers: list[str], topics: list[str], category: str) -> str:
        if tickers:
            return (
                f"This development is connected to {', '.join(tickers)} and may be "
                "relevant to the portfolio or investment watchlist."
            )
        if topics:
            return (
                f"This is a meaningful update in {', '.join(topics[:3])}, with possible "
                "implications for U.S. markets, technology, or policy."
            )
        return f"This may be useful context for the broader {category} news landscape."


def apply_analysis(story: Story, analysis: Analysis) -> None:
    for article in story.articles:
        article.category = analysis.category
        article.importance = analysis.importance
        article.summary = analysis.summary
        article.why_matters = analysis.why_matters
        article.related_tickers = sorted(
            set(article.related_tickers) | set(analysis.related_tickers)
        )
        article.related_topics = sorted(
            set(article.related_topics) | set(analysis.related_topics)
        )
