"""Editable local intentions, separate from operational course and calendar records."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

from app.core.actors import ActorContext, OwnerAuthorizationPolicy
from app.core.commands import CommandResponse
from app.core.config import PROJECT_ROOT, configured_data_root, external_path

PRIVATE_SECTION_MARKER = "<!-- private -->"
_TIMELINE_PREFIXES = ("ongoing goals", "course options", "planning notes", "timeline", "milestones")
_TIMELINE_PERIOD = re.compile(r"(?:(?:spring|summer|fall|autumn|winter)\s+)?[0-9]{4}\b", re.IGNORECASE)
PLAN_ITEM = re.compile(
    r"^[ \t]*(?:[-*+]|[0-9]+[.)])[ \t]+"
    r"(?:\[(?P<status>[ xX])\][ \t]+)?(?P<text>\S.*)$"
)


def personal_plan_path() -> Path:
    return external_path("PERSONAL_OPS_PLAN_PATH") or (
        (configured_data_root() or PROJECT_ROOT) / "docs" / "PERSONAL_PLAN.md"
    )


@dataclass(frozen=True)
class EditablePlanSection:
    index: int
    title: str
    body: str
    private: bool = False
    body_start: int = 0


class PersonalPlan:
    def __init__(self, path: Path):
        self.path = path
        self._lock = RLock()

    def read(self) -> tuple[str, str]:
        with self._lock:
            content = self.path.read_text(encoding="utf-8") if self.path.exists() else "# Timeline & Wishlist\n"
            return content, hashlib.sha256(content.encode("utf-8")).hexdigest()

    def save(self, content: str, revision: str) -> None:
        content = self._compact_spacing(content)
        self._validate_size(content)
        with self._lock:
            self._write(content, self._read_revision(revision))

    @staticmethod
    def _validate_size(content: str) -> None:
        if not content.strip() or len(content.encode("utf-8")) > 100_000:
            raise ValueError("Enter a plan between 1 and 100,000 bytes.")

    def _read_revision(self, revision: str) -> str:
        content, current_revision = self.read()
        if revision != current_revision:
            raise ValueError("The plan changed since you opened it. Copy your edits, then reload before saving.")
        return content

    def _write(self, content: str, previous: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.with_suffix(".md.bak").write_text(previous, encoding="utf-8")
        temporary = self.path.with_suffix(".md.tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(self.path)

    @staticmethod
    def _compact_spacing(content: str) -> str:
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        content = "\n".join(line.rstrip() for line in content.splitlines())
        content = re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", content)
        return re.sub(r"(?m)^(\s*[-*+] .+)\n\n(?=\s*[-*+] )", r"\1\n", content)

    @staticmethod
    def sections(content: str) -> tuple[EditablePlanSection, ...]:
        matches = tuple(re.finditer(r"(?m)^##[ \t]+([^\n]+)\n?", content))
        sections = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
            raw_body = content[match.end():end]
            body = raw_body.lstrip()
            body_start = end - len(body)
            private = body.startswith(PRIVATE_SECTION_MARKER)
            if private:
                body = body[len(PRIVATE_SECTION_MARKER):].lstrip()
                body_start = end - len(body)
            sections.append(
                EditablePlanSection(index, match.group(1).strip(), body.rstrip(), private, body_start)
            )
        return tuple(sections)

    def set_item_completed(self, index: int, line_index: int, completed: bool, revision: str) -> None:
        with self._lock:
            content = self._read_revision(revision)
            sections = self.sections(content)
            if not 0 <= index < len(sections):
                raise ValueError("That plan section no longer exists. Reload and try again.")
            section = sections[index]
            lines = section.body.splitlines(keepends=True)
            if not 0 <= line_index < len(lines):
                raise ValueError("That plan item no longer exists. Reload and try again.")
            item = PLAN_ITEM.match(lines[line_index].rstrip("\r\n"))
            if item is None:
                raise ValueError("Choose a list item to mark complete.")
            status = item["status"]
            if (status in ("x", "X")) == completed:
                return
            line_start = section.body_start + sum(len(line) for line in lines[:line_index])
            # Change only the task marker so the rest of the Markdown stays intact.
            if status is None:
                position = line_start + item.start("text")
                updated = content[:position] + "[x] " + content[position:]
            else:
                position = line_start + item.start("status")
                updated = content[:position] + ("x" if completed else " ") + content[position + 1:]
            self._validate_size(updated)
            self._write(updated, content)

    def update_section(self, index: int, title: str, body: str, revision: str) -> None:
        title = title.strip()
        body = self._compact_spacing(body).strip()
        if not title or "\n" in title or len(title) > 200:
            raise ValueError("Enter a section title between 1 and 200 characters.")
        if len(body.encode("utf-8")) > 50_000:
            raise ValueError("Keep each section under 50,000 bytes.")
        with self._lock:
            content = self._read_revision(revision)
            sections = list(self.sections(content))
            if index < 0 or index >= len(sections):
                raise ValueError("That plan section no longer exists. Reload and try again.")
            sections[index] = EditablePlanSection(index, title, body, sections[index].private)
            first_section = re.search(r"(?m)^##[ \t]+", content)
            preamble = content[:first_section.start()].strip() if first_section else content.strip()
            blocks = [preamble] if preamble else []
            blocks.extend(
                (f"## {section.title}\n"
                 + (PRIVATE_SECTION_MARKER + "\n" if section.private else "")
                 + section.body).rstrip() for section in sections
            )
            self.save("\n\n".join(blocks).rstrip() + "\n", revision)


class PersonalPlanReports:
    def __init__(self, plan: PersonalPlan, authorization: OwnerAuthorizationPolicy):
        self.plan = plan
        self.authorization = authorization

    def _sections(self, actor: ActorContext):
        self.authorization.require_read(actor)
        content, _ = self.plan.read()
        return [(section.title, section.body) for section in self.plan.sections(content)
                if not section.private]

    def _report(
        self, actor: ActorContext, title: str, matches_heading: Callable[[str], bool], intro: str
    ) -> CommandResponse:
        sections = self._sections(actor)
        blocks = [f"**{title}**\n{intro}".strip()]
        for heading, body in sections:
            if matches_heading(heading):
                blocks.append(f"**{heading}**\n{body}")
        if len(blocks) == 1:
            blocks.append("No matching sections in your plan yet.")
        blocks.append("Edit your saved plan in Personal Ops → Timeline & Wishlist, or docs/PERSONAL_PLAN.md. Changes appear here on your next command.")
        return CommandResponse(tuple(blocks), single_message=True)

    def wishlist(self, actor: ActorContext) -> CommandResponse:
        return self._report(
            actor,
            "Wishlist",
            lambda heading: heading.startswith("Purchase wishlist"),
            "Future possibilities; no purchases committed.",
        )

    def timeline(self, actor: ActorContext) -> CommandResponse:
        return self._report(
            actor,
            "Timeline",
            lambda heading: heading.casefold().startswith(_TIMELINE_PREFIXES)
            or bool(_TIMELINE_PERIOD.match(heading)),
            "Goals, milestones, and plans from your saved plan.",
        )
