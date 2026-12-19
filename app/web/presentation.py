from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re

from app.application.intelligence.models import NewsBrief, TimelineItem, UnifiedActionItem, UnifiedReport
from app.application.personal_plan import PLAN_ITEM
from app.core.commands import CommandResponse
from app.modules.news.models import clean_text


@dataclass(frozen=True, slots=True)
class ReportItemView:
    text: str
    details: tuple[str, ...] = ()
    source_label: str = ""
    source_url: str = ""
    plan_line: int | None = None
    completed: bool = False


@dataclass(frozen=True, slots=True)
class ReportGroupView:
    title: str
    paragraphs: tuple[str, ...]
    items: tuple[ReportItemView, ...]


@dataclass(frozen=True, slots=True)
class ReportBlockView:
    title: str
    paragraphs: tuple[str, ...]
    items: tuple[ReportItemView, ...]
    groups: tuple[ReportGroupView, ...]


@dataclass(frozen=True, slots=True)
class ActionView:
    title: str
    source: str
    priority: str
    urgency: str
    reason: str
    deadline: str
    estimated: str
    availability: str
    sources: tuple[str, ...]
    citations: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class TimelineView:
    title: str
    timing: str
    location: str
    source: str


@dataclass(frozen=True, slots=True)
class NewsStoryView:
    title: str
    summary: str
    why: str
    outlook: str
    sources: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class NewsBriefView:
    title: str
    detail: str
    url: str
    importance: int
    editorial: bool
    overview: str = ""
    stories: tuple[NewsStoryView, ...] = ()
    coverage: str = ""


@dataclass(frozen=True, slots=True)
class DailyView:
    title: str
    date_label: str
    timeline: tuple[TimelineView, ...]
    priorities: tuple[ActionView, ...]
    attention: tuple[ActionView, ...]
    fitness: ActionView | None
    news: tuple[NewsBriefView, ...]
    unavailable: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RecordView:
    record_id: int | str | None
    title: str
    meta: str
    detail: str
    link: str
    kind: str
    source_message_id: int | None = None
    subject: str = ""
    body_text: str = ""


def daily_view(report: UnifiedReport) -> DailyView:
    return DailyView(
        title=report.title,
        date_label=report.generated_at.strftime("%A, %B %d"),
        timeline=tuple(timeline_view(item, report.generated_at) for item in report.timeline),
        priorities=tuple(action_view(item, report.generated_at) for item in report.priorities),
        attention=tuple(action_view(item, report.generated_at) for item in report.attention_items),
        fitness=(
            None
            if report.fitness_action is None
            else action_view(report.fitness_action, report.generated_at)
        ),
        news=tuple(news_brief_view(item) for item in report.news),
        unavailable=report.unavailable_modules,
    )


def action_view(item: UnifiedActionItem, now: datetime) -> ActionView:
    if item.due_at is not None:
        deadline = item.due_at.astimezone(now.tzinfo).strftime("%b %d, %I:%M %p").replace(" 0", " ")
    elif item.due_date is not None:
        deadline = item.due_date.strftime("%b %d")
    elif item.starts_at is not None:
        deadline = item.starts_at.astimezone(now.tzinfo).strftime("%b %d, %I:%M %p").replace(" 0", " ")
    else:
        deadline = "No deadline"
    return ActionView(
        title=item.title,
        source=_module_label(item.source_module),
        priority=item.priority.value.title(),
        urgency=item.urgency.value.replace("_", " ").title(),
        reason=item.reason,
        deadline=deadline,
        estimated="" if item.estimated_minutes is None else f"{item.estimated_minutes} min",
        availability="" if item.availability is None else item.availability.reason,
        sources=tuple(_module_label(source.module) for source in item.sources),
        citations=tuple(
            (reference.label, reference.source_reference)
            for reference in item.knowledge_references
        ),
    )


def timeline_view(item: TimelineItem, now: datetime) -> TimelineView:
    if item.all_day:
        timing = "All day"
    else:
        start = item.starts_at.astimezone(now.tzinfo)
        end = item.ends_at.astimezone(now.tzinfo)
        timing = (
            f"{start.strftime('%I:%M %p').lstrip('0')} - "
            f"{end.strftime('%I:%M %p').lstrip('0')}"
        )
    return TimelineView(item.title, timing, item.location, _module_label(item.source_module))


def news_brief_view(item: NewsBrief) -> NewsBriefView:
    if not item.editorial:
        return NewsBriefView(
            item.title, item.detail, safe_external_url(item.url), item.importance, False
        )
    lines = item.detail.strip().splitlines()
    overview_parts: list[str] = []
    stories: list[NewsStoryView] = []
    coverage = ""
    current: dict[str, object] | None = None

    def finish_story() -> None:
        nonlocal current
        if current is not None:
            stories.append(NewsStoryView(
                title=str(current["title"]),
                summary=" ".join(current["summary"]),
                why=" ".join(current["why"]),
                outlook=" ".join(current["outlook"]),
                sources=tuple(current["sources"]),
            ))
        current = None

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        story_match = re.fullmatch(r"-\s+\*\*(.+?)\*\*", line)
        if story_match:
            finish_story()
            current = {"title": _inline_plain(story_match.group(1)), "summary": [], "why": [], "outlook": [], "sources": []}
            continue
        if line.startswith("*") and line.endswith("*") and not line.startswith("**"):
            finish_story()
            coverage = _inline_plain(line)
            continue
        if current is None:
            overview_parts.append(_inline_plain(line))
            continue
        if line.startswith("**Why it matters:**"):
            current["why"].append(_inline_plain(line.removeprefix("**Why it matters:**")))
        elif line.startswith("**My take / what to watch:**"):
            current["outlook"].append(_inline_plain(line.removeprefix("**My take / what to watch:**")))
        elif line.startswith("Sources:"):
            current["sources"].extend(_markdown_links(line.removeprefix("Sources:").strip()))
        else:
            current["summary"].append(_inline_plain(line))
    finish_story()
    return NewsBriefView(
        item.title,
        item.detail,
        safe_external_url(item.url),
        item.importance,
        True,
        overview=" ".join(overview_parts),
        stories=tuple(stories),
        coverage=coverage,
    )


def command_blocks(response: CommandResponse) -> tuple[ReportBlockView, ...]:
    return tuple(report_block(block) for block in response.blocks if block.strip())


def report_block(value: str, *, plan_title: str | None = None) -> ReportBlockView:
    """Turn the small Markdown subset used by command reports into web structure."""
    is_plan = plan_title is not None
    lines = (value if is_plan else value.strip()).splitlines()
    title = _inline_plain(plan_title) if is_plan else ""
    paragraphs: list[str] = []
    items: list[ReportItemView] = []
    groups: list[ReportGroupView] = []
    group_title = ""
    group_paragraphs: list[str] = []
    group_items: list[ReportItemView] = []
    current_item: dict[str, object] | None = None

    def flush_item() -> None:
        nonlocal current_item
        if current_item is None:
            return
        item = ReportItemView(
            text=str(current_item["text"]),
            details=tuple(current_item["details"]),
            source_label=str(current_item["source_label"]),
            source_url=str(current_item["source_url"]),
            plan_line=current_item["plan_line"],
            completed=bool(current_item["completed"]),
        )
        (group_items if group_title else items).append(item)
        current_item = None

    def flush_group() -> None:
        nonlocal group_title, group_paragraphs, group_items
        flush_item()
        if group_title or group_paragraphs or group_items:
            groups.append(
                ReportGroupView(
                    group_title,
                    tuple(group_paragraphs),
                    tuple(group_items),
                )
            )
        group_title, group_paragraphs, group_items = "", [], []

    for index, raw_line in enumerate(lines):
        line = raw_line.strip()
        if not line:
            continue
        heading = _bold_heading(line)
        if heading is not None:
            flush_item()
            if not is_plan and index == 0 and not title:
                title = heading
            else:
                flush_group()
                group_title = heading
            continue
        plan_item = PLAN_ITEM.match(raw_line) if is_plan else None
        if plan_item is not None or (not is_plan and line.startswith(("- ", "* "))):
            flush_item()
            current_item = {
                "text": _inline_plain(plan_item["text"] if plan_item is not None else line[2:]),
                "details": [],
                "source_label": "",
                "source_url": "",
                "plan_line": index if plan_item is not None else None,
                "completed": plan_item is not None and plan_item["status"] in ("x", "X"),
            }
            continue
        text = _inline_plain(line)
        if current_item is not None and (raw_line[:1].isspace() or _markdown_link(line)):
            link = _markdown_link(line)
            if link is not None:
                current_item["source_label"], current_item["source_url"] = link
            else:
                current_item["details"].append(text)
            continue
        flush_item()
        (group_paragraphs if group_title else paragraphs).append(text)
    flush_item()
    flush_group()
    if not title and paragraphs:
        first = paragraphs.pop(0)
        if len(first) <= 80 and len(paragraphs) + len(items) + len(groups) > 0:
            title = first
        else:
            paragraphs.insert(0, first)
    return ReportBlockView(title, tuple(paragraphs), tuple(items), tuple(groups))


def plan_sections(content: str) -> tuple[ReportBlockView, ...]:
    sections: list[ReportBlockView] = []
    for block in content.split("\n## ")[1:]:
        heading, _, body = block.partition("\n")
        sections.append(report_block(f"**{heading.strip()}**\n{body.strip()}"))
    return tuple(sections)


def record_view(value: object, *, timezone_name: str = "America/New_York") -> RecordView:
    primary = getattr(value, "primary", None)
    if primary is not None:
        published_at = getattr(primary, "published_at", None)
        release = ""
        if published_at is not None:
            from zoneinfo import ZoneInfo

            release = published_at.astimezone(ZoneInfo(timezone_name)).strftime(
                "%b %d, %Y at %I:%M %p"
            ).replace(" 0", " ")
        source = str(getattr(primary, "source", ""))
        meta = f"{source} · Released {release}" if release else source
        return RecordView(
            None,
            str(getattr(primary, "headline", "Stored story")),
            meta,
            _short_news_summary(
                str(getattr(primary, "summary", "") or getattr(primary, "description", ""))
            ),
            safe_external_url(getattr(primary, "url", "")),
            "news",
        )
    document = getattr(value, "document", None)
    citation = getattr(value, "citation", None)
    if document is not None and citation is not None:
        return RecordView(
            getattr(document, "id", None),
            str(getattr(document, "title", "Knowledge result")),
            str(getattr(citation, "label", "Cited evidence")),
            str(getattr(getattr(value, "chunk", None), "text", ""))[:700],
            safe_external_url(getattr(citation, "source_reference", "")),
            "knowledge_result",
        )
    record_id = getattr(value, "id", None)
    title = next(
        (
            str(candidate)
            for candidate in (
                getattr(value, "title", None),
                getattr(value, "name", None),
                getattr(value, "subject", None),
                getattr(value, "code", None),
                getattr(value, "company", None),
            )
            if candidate
        ),
        type(value).__name__.replace("View", ""),
    )

    role = getattr(value, "role_title", None)
    if role and getattr(value, "company", None):
        title = f"{value.company} — {role}"
    status = getattr(value, "status", "")
    priority = getattr(value, "priority", "")
    due = getattr(value, "due_at", None) or getattr(value, "due_date", None)
    meta_parts = [enum_label(item) for item in (status, priority) if item]
    if due:
        meta_parts.append(str(due))
    detail = next(
        (
            str(candidate)
            for candidate in (
                getattr(value, "description", None),
                getattr(value, "notes", None),
                getattr(value, "rationale", None),
                getattr(value, "body_text", None),
            )
            if candidate
        ),
        "",
    )
    return RecordView(
        record_id,
        title,
        " · ".join(meta_parts),
        detail[:700],
        "",
        type(value).__name__.casefold(),
        source_message_id=getattr(value, "source_message_id", None),
        subject=str(getattr(value, "subject", "")),
        body_text=str(getattr(value, "body_text", "")),
    )


def _short_news_summary(value: str) -> str:
    """Keep dashboard cards to one or two plain-language sentences."""
    text = clean_text(value)
    if not text:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    result = " ".join(sentences[:2]).strip()
    if len(result) > 300:
        result = result[:298].rsplit(" ", 1)[0].rstrip() + "…"
    return result


def record_views(values, *, timezone_name: str = "America/New_York") -> tuple[RecordView, ...]:
    return tuple(record_view(value, timezone_name=timezone_name) for value in values)


def safe_external_url(value: object) -> str:
    text = str(value or "").strip()
    return text if text.startswith(("https://", "http://")) else ""


def enum_label(value: object) -> str:
    raw = str(getattr(value, "value", value))
    return raw.replace("_", " ").replace("-", " ").title()


def _plain(value: str) -> str:
    return value.replace("**", "").replace("`", "'").strip()


def _bold_heading(value: str) -> str | None:
    if value.startswith("**") and value.endswith("**") and len(value) > 4:
        inner = value[2:-2].strip()
        if "**" not in inner:
            return _inline_plain(inner)
    return None


def _inline_plain(value: str) -> str:
    text = value.replace("**", "").replace("`", "'").strip()
    if text.startswith("*") and text.endswith("*") and len(text) > 2:
        text = text[1:-1].strip()
    return text


def _markdown_link(value: str) -> tuple[str, str] | None:
    match = re.fullmatch(r"\[([^\]]+)\]\((https?://[^)]+)\)", value.strip())
    if match is None:
        return None
    return match.group(1).strip(), match.group(2).strip()


def _markdown_links(value: str) -> tuple[tuple[str, str], ...]:
    return tuple(
        (match.group(1).strip(), safe_external_url(match.group(2).strip()))
        for match in re.finditer(r"\[([^\]]+)\]\((https?://[^)]+)\)", value)
        if safe_external_url(match.group(2).strip())
    )


def _module_label(value: str) -> str:
    return "SHPE" if value.casefold() == "shpe" else value.title()


__all__ = [
    "ActionView",
    "DailyView",
    "ReportBlockView",
    "ReportGroupView",
    "ReportItemView",
    "NewsBriefView",
    "NewsStoryView",
    "RecordView",
    "TimelineView",
    "action_view",
    "command_blocks",
    "plan_sections",
    "report_block",
    "daily_view",
    "enum_label",
    "safe_external_url",
    "record_view",
    "record_views",
    "timeline_view",
    "news_brief_view",
]
