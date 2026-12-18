from __future__ import annotations

import re
from difflib import SequenceMatcher

from .models import Article, Story


STOP_WORDS = {
    "a", "an", "and", "at", "for", "from", "in", "of", "on", "the", "to", "with",
}

WORD_NORMALIZATIONS = {
    "announced": "announce",
    "announces": "announce",
    "announcing": "announce",
    "launches": "launch",
    "launched": "launch",
    "reports": "report",
    "reported": "report",
}


def _headline_words(headline: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", headline.lower())
    return [WORD_NORMALIZATIONS.get(word, word) for word in words if word not in STOP_WORDS]


def headline_similarity(first: str, second: str) -> float:
    first_words = _headline_words(first)
    second_words = _headline_words(second)
    if not first_words or not second_words:
        return 0.0
    sequence = SequenceMatcher(None, " ".join(first_words), " ".join(second_words)).ratio()
    first_set, second_set = set(first_words), set(second_words)
    jaccard = len(first_set & second_set) / len(first_set | second_set)
    return max(sequence, jaccard)


def are_duplicates(first: Article, second: Article) -> bool:
    if first.normalized_url == second.normalized_url:
        return True
    hours_apart = abs((first.published_at - second.published_at).total_seconds()) / 3600
    if hours_apart > 48:
        return False
    similarity = headline_similarity(first.headline, second.headline)
    related_first = set(first.related_tickers) | set(first.related_topics)
    related_second = set(second.related_tickers) | set(second.related_topics)
    related_overlap = bool(related_first & related_second)
    return similarity >= 0.78 or (similarity >= 0.60 and related_overlap)


def group_duplicates(articles: list[Article]) -> list[Story]:
    groups: list[Story] = []
    for article in sorted(articles, key=lambda item: item.published_at):
        for group in groups:
            if any(are_duplicates(article, member) for member in group.articles):
                group.articles.append(article)
                break
        else:
            groups.append(Story([article]))
    return groups
