from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT, load_yaml

from .models import TaskPriority


@dataclass(frozen=True, slots=True)
class ChecklistTemplateItem:
    title: str
    due_days_before: int = 0
    priority: TaskPriority = TaskPriority.NORMAL
    description: str = ""


@dataclass(frozen=True, slots=True)
class SHPEConfig:
    checklist_templates: dict[str, tuple[ChecklistTemplateItem, ...]]

    def template(self, name: str) -> tuple[ChecklistTemplateItem, ...] | None:
        return self.checklist_templates.get(normalize_template_name(name))


def load_shpe_config(path: Path | None = None) -> SHPEConfig:
    raw = load_yaml(path or PROJECT_ROOT / "config" / "shpe.yaml")
    raw_templates = raw.get("checklist_templates", {})
    if not isinstance(raw_templates, dict):
        raise ValueError("checklist_templates must be a mapping")

    templates: dict[str, tuple[ChecklistTemplateItem, ...]] = {}
    for raw_name, raw_items in raw_templates.items():
        name = normalize_template_name(str(raw_name))
        if not name:
            raise ValueError("Checklist template names cannot be empty")
        if not isinstance(raw_items, list):
            raise ValueError(f"Checklist template '{name}' must be a list")
        items = tuple(_parse_item(item, name) for item in raw_items)
        normalized_titles = [item.title.casefold() for item in items]
        if len(normalized_titles) != len(set(normalized_titles)):
            raise ValueError(f"Checklist template '{name}' contains duplicate titles")
        templates[name] = items
    return SHPEConfig(templates)


def normalize_template_name(value: str) -> str:
    return "_".join(value.strip().casefold().replace("-", " ").split())


def _parse_item(value: Any, template_name: str) -> ChecklistTemplateItem:
    if isinstance(value, str):
        title = value.strip()
        raw_days = 0
        raw_priority: Any = TaskPriority.NORMAL.value
        description = ""
    elif isinstance(value, dict):
        title = str(value.get("title", "")).strip()
        raw_days = value.get("due_days_before", 0)
        raw_priority = value.get("priority", TaskPriority.NORMAL.value)
        description = str(value.get("description", "")).strip()
    else:
        raise ValueError(
            f"Checklist template '{template_name}' items must be text or mappings"
        )
    if not title:
        raise ValueError(f"Checklist template '{template_name}' has an empty task title")
    if isinstance(raw_days, bool) or not isinstance(raw_days, int) or raw_days < 0:
        raise ValueError(
            f"Checklist template '{template_name}' due_days_before must be non-negative"
        )
    try:
        priority = TaskPriority(str(raw_priority).strip().casefold())
    except ValueError as exc:
        raise ValueError(
            f"Checklist template '{template_name}' has an invalid priority"
        ) from exc
    return ChecklistTemplateItem(title, raw_days, priority, description)
