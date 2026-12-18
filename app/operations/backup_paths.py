from pathlib import Path

from app.application.budget import private_budget_path
from app.application.focus_history import private_focus_path
from app.application.life_roadmap import private_life_roadmap_path
from app.application.personal_plan import personal_plan_path
from app.application.profile import private_profile_path
from app.application.todo_connections import private_connections_path
from app.application.voice_diary import private_data_directory, private_diary_path
from app.core.config import AppSettings


_DATABASE = "data/personal_ops.db"
_PLAN = "docs/PERSONAL_PLAN.md"
_DATABASE_SIBLINGS = ("personal-todos.json", "personal-library.json")
_PRIVATE_STORES = {
    "private/diary/voice-diary.sqlite3": private_diary_path,
    "private/profile/profile.sqlite3": private_profile_path,
    "private/budget/budget.sqlite3": private_budget_path,
    "private/focus/focus-history.sqlite3": private_focus_path,
    "private/connections/todo-connections.sqlite3": private_connections_path,
    "private/roadmap/life-roadmap.sqlite3": private_life_roadmap_path,
}
BACKUP_FILES = frozenset((
    _DATABASE,
    _PLAN,
    *(f"data/{name}" for name in _DATABASE_SIBLINGS),
    *_PRIVATE_STORES,
))


def backup_sources(settings: AppSettings) -> dict[str, Path]:
    sources = {_DATABASE: settings.database_path, _PLAN: personal_plan_path()}
    sources.update({f"data/{name}": settings.database_path.with_name(name) for name in _DATABASE_SIBLINGS})
    sources.update({name: locate() for name, locate in _PRIVATE_STORES.items()})
    return sources


def private_backup_directory() -> Path:
    return private_data_directory() / "backups"
