"""Editable local intentions, separate from operational course and calendar records."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
import re

from app.core.actors import ActorContext, OwnerAuthorizationPolicy
from app.core.commands import CommandResponse
from app.core.config import PROJECT_ROOT, configured_data_root

PRIVATE_SECTION_MARKER = "<!-- private -->"


def personal_plan_path() -> Path:
    return (configured_data_root() or PROJECT_ROOT) / "docs" / "PERSONAL_PLAN.md"


@dataclass(frozen=True)
class EditablePlanSection:
    index: int
    title: str
    body: str
    private: bool = False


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
        if not content.strip() or len(content.encode("utf-8")) > 100_000:
            raise ValueError("Enter a plan between 1 and 100,000 bytes.")
        with self._lock:
            previous, current_revision = self.read()
            if revision != current_revision:
                raise ValueError("The plan changed since you opened it. Copy your edits, then reload before saving.")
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
            body = content[match.end():end].strip()
            private = body.startswith(PRIVATE_SECTION_MARKER)
            if private:
                body = body[len(PRIVATE_SECTION_MARKER):].strip()
            sections.append(
                EditablePlanSection(index, match.group(1).strip(), body, private)
            )
        return tuple(sections)

    def update_section(self, index: int, title: str, body: str, revision: str) -> None:
        title = title.strip()
        body = self._compact_spacing(body).strip()
        if not title or "\n" in title or len(title) > 200:
            raise ValueError("Enter a section title between 1 and 200 characters.")
        if len(body.encode("utf-8")) > 50_000:
            raise ValueError("Keep each section under 50,000 bytes.")
        with self._lock:
            content, current_revision = self.read()
            if revision != current_revision:
                raise ValueError("The plan changed since you opened it. Copy your edits, then reload before saving.")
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

    def _report(self, actor, title, prefixes, intro=""):
        sections = self._sections(actor)
        blocks = [f"**{title}**\n{intro}".strip()]
        for heading, body in sections:
            if heading.startswith(prefixes):
                blocks.append(f"**{heading}**\n{body}")
        if len(blocks) == 1:
            blocks.append("No matching sections in your plan yet.")
        blocks.append("Edit your saved plan in Personal Ops → Timeline & Wishlist, or docs/PERSONAL_PLAN.md. Changes appear here on your next command.")
        return CommandResponse(tuple(blocks), single_message=True)

    def wishlist(self, actor: ActorContext):
        return self._report(actor, "Wishlist", ("Purchase wishlist",),
                            "Future possibilities; no purchases committed.")

    def timeline(self, actor: ActorContext):
        return self._report(actor, "Timeline · 2026–2028",
                            ("Ongoing goals", "Course options", "Fall 2026", "Winter 2026–2027 break", "Spring 2027", "Summer 2027", "Fall 2027", "Winter 2027", "Spring 2028", "Planning notes"),
                            "Classes first. Plans and interests in one place; choose when to start.")
