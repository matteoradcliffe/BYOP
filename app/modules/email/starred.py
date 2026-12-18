from __future__ import annotations

import json
import html
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from app.integrations.email import EmailMessage


@dataclass(frozen=True, slots=True)
class StarredSummaryContent:
    summary: str
    action: str | None = None
    deadline_date: date | None = None
    deadline_text: str | None = None


class StarredSummarizer(Protocol):
    def summarize(self, message: EmailMessage) -> StarredSummaryContent: ...


class DeterministicStarredSummarizer:
    """Subject-first fallback that rejects links and newsletter boilerplate."""

    _month_date = re.compile(
        r"\b(?:by|due|before)\s+((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}(?:,?\s+\d{4})?)\b",
        re.IGNORECASE,
    )
    _iso_date = re.compile(r"\b(?:by|due|before)\s+(\d{4}-\d{2}-\d{2})\b", re.IGNORECASE)

    def summarize(self, message: EmailMessage) -> StarredSummaryContent:
        subject = _clean_text(message.subject)
        body = _clean_email_text(message.plain_text or message.snippet)
        summary = _subject_summary(subject, body)
        deadline_date, deadline_text = self._deadline(
            f"{subject}. {body}", message.received_at
        )
        return StarredSummaryContent(summary, None, deadline_date, deadline_text)

    def _deadline(self, body: str, received_at: datetime) -> tuple[date | None, str | None]:
        iso = self._iso_date.search(body)
        if iso:
            try:
                return date.fromisoformat(iso.group(1)), iso.group(0)
            except ValueError:
                pass
        month = self._month_date.search(body)
        if month:
            raw = month.group(1)
            for pattern in ("%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
                try:
                    return datetime.strptime(raw, pattern).date(), month.group(0)
                except ValueError:
                    pass
            for pattern in ("%B %d", "%b %d"):
                try:
                    parsed = datetime.strptime(raw, pattern).date().replace(year=received_at.year)
                    if parsed < received_at.date() - timedelta(days=30):
                        parsed = parsed.replace(year=parsed.year + 1)
                    return parsed, month.group(0)
                except ValueError:
                    pass
        tomorrow = re.search(r"\b(?:by|due)\s+tomorrow\b", body, re.IGNORECASE)
        if tomorrow:
            return received_at.date() + timedelta(days=1), tomorrow.group(0)
        return None, None


_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\((?:https?://)[^)]+\)")
_BOILERPLATE = re.compile(
    r"\b(view (?:this email )?in (?:your )?browser|unsubscribe|manage preferences|"
    r"privacy policy|open in browser|%opentrack%|having trouble viewing)\b",
    re.IGNORECASE,
)


def _clean_text(value: str) -> str:
    value = html.unescape(value or "")
    value = value.replace("\u200b", " ").replace("\u00ad", " ").replace("͏", " ")
    value = _MARKDOWN_LINK.sub(r"\1", value)
    value = _URL.sub(" ", value)
    value = re.sub(r"[-_=*]{5,}", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" -|•")
    return value


def _clean_email_text(value: str) -> str:
    cleaned = _clean_text(value)
    candidates = re.split(r"(?<=[.!?])\s+|\s*[|]\s*", cleaned)
    useful: list[str] = []
    for candidate in candidates:
        sentence = candidate.strip()
        if not sentence or _BOILERPLATE.search(sentence):
            continue
        if re.fullmatch(r"(?:hi|hello)(?: [^\W\d_]+){0,2}[,.!]?", sentence, re.IGNORECASE):
            continue
        if len(sentence) < 12 or sentence.count("/") > 2:
            continue
        useful.append(sentence)
        if len(useful) == 2:
            break
    return " ".join(useful)


def _subject_summary(subject: str, body: str) -> str:
    normalized = subject.strip()
    lowered = normalized.casefold()
    if "reserve your spot" in lowered:
        phrase = re.search(r"reserve your spot(?: for)?\s+(.+?)(?:\s*[|]\s*|$)", normalized, re.IGNORECASE)
        detail = phrase.group(1).strip(" .!-") if phrase else "the event"
        return _one_sentence(f"Reserve your spot for {detail}")
    if "check off your resume and transcript" in lowered:
        return "Review and complete the resume and transcript items for your application."
    if "applications are now live" in lowered or "apply today" in lowered:
        topic = re.sub(r"\s*[–—-]\s*apply today.*$", "", normalized, flags=re.IGNORECASE)
        topic = re.sub(r"\s+applications are now live.*$", "", topic, flags=re.IGNORECASE).strip(" :–—-")
        return _one_sentence(f"Apply for the {topic.lower()} opportunities if you are interested")
    if lowered.startswith("you're going to ") or lowered.startswith("you’re going to "):
        trip = re.sub(r"^you['’]re going to\s+", "", normalized, flags=re.IGNORECASE)
        trip = re.sub(r"\s*\([^)]*\)!?$", "", trip).strip()
        return _one_sentence(f"Your flight to {trip} is confirmed")
    if lowered.startswith("confirmed:") and "trip" in lowered:
        trip = re.sub(r"^confirmed:\s*your\s+", "", normalized, flags=re.IGNORECASE)
        trip = re.sub(r",?\s*here['’]s your .*?$", "", trip, flags=re.IGNORECASE).strip()
        return _one_sentence(f"Your {trip} is confirmed")

    action = re.search(
        r"\b(?:please\s+)?(reply|respond|submit|review|confirm|complete|schedule|register|pay|sign|send|upload)\b[^.!?]{0,220}",
        body,
        re.IGNORECASE,
    )
    if action:
        return _one_sentence(action.group(0))
    if body:
        first = re.split(r"(?<=[.!?])\s+", body, maxsplit=1)[0]
        return _one_sentence(first)
    return _one_sentence(re.sub(r"^(?:reminder|confirmed|action required)\s*:\s*", "", normalized, flags=re.IGNORECASE))


def _one_sentence(value: str) -> str:
    cleaned = _clean_text(value)
    cleaned = re.split(r"(?<=[.!?])\s+", cleaned, maxsplit=1)[0].strip(" .")
    if len(cleaned) > 280:
        cleaned = cleaned[:277].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    if not cleaned:
        return "This starred email has no usable preview."
    return cleaned if cleaned.endswith((".", "!", "?", "…")) else cleaned + "."


class OpenAIStarredSummarizer:
    """Optional concise model summary with strict validation and local fallback."""

    def __init__(self, api_key: str, model: str, fallback: StarredSummarizer | None = None) -> None:
        self.api_key = api_key
        self.model = model
        self.fallback = fallback or DeterministicStarredSummarizer()

    def summarize(self, message: EmailMessage) -> StarredSummaryContent:
        try:
            from openai import OpenAI

            content = (message.plain_text or message.snippet)[:12000]
            prompt = (
                "Return JSON with summary, action, deadline_date, deadline_text. "
                "Summary must be exactly one concise sentence explaining what the user needs to do; "
                "if nothing is required, state what the email confirms or announces. Never include URLs, tracking text, or newsletter boilerplate. action must be null. "
                "deadline_date must be YYYY-MM-DD only when explicitly stated; never infer one. "
                f"Received: {message.received_at.date().isoformat()}\n"
                f"From: {message.sender.address if message.sender else ''}\n"
                f"Subject: {message.subject}\nContent: {content}"
            )
            response = OpenAI(api_key=self.api_key).responses.create(
                model=self.model,
                input=prompt,
                max_output_tokens=500,
            )
            raw = json.loads(response.output_text)
            summary = " ".join(str(raw.get("summary", "")).split())[:600]
            if not summary:
                raise ValueError("missing summary")
            action = None
            deadline_text = " ".join(str(raw["deadline_text"]).split())[:200] if raw.get("deadline_text") else None
            deadline = date.fromisoformat(raw["deadline_date"]) if raw.get("deadline_date") and deadline_text else None
            return StarredSummaryContent(_one_sentence(summary), action, deadline, deadline_text)
        except Exception:
            return self.fallback.summarize(message)


__all__ = [
    "DeterministicStarredSummarizer",
    "OpenAIStarredSummarizer",
    "StarredSummarizer",
    "StarredSummaryContent",
]
