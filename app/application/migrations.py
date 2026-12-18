from __future__ import annotations

from pathlib import Path

from app.core.migrations import AppliedMigration, MigrationRunner
from app.modules.career.migrations import CAREER_MANAGER_CORE_MIGRATION
from app.modules.email.migrations import (
    EMAIL_ASSISTANT_CORE_MIGRATION,
    EMAIL_STARRED_SUMMARIES_MIGRATION,
)
from app.modules.fitness.migrations import FITNESS_CORE_MIGRATION
from app.modules.knowledge.migrations import PERSONAL_KNOWLEDGE_CORE_MIGRATION
from app.modules.news.migrations import NEWS_BASELINE_MIGRATION
from app.modules.school.migrations import SCHOOL_CERTIFICATION_CORE_MIGRATION
from app.modules.shpe.migrations import SHPE_CORE_MIGRATION


APPLICATION_MIGRATIONS = (
    NEWS_BASELINE_MIGRATION,
    SHPE_CORE_MIGRATION,
    FITNESS_CORE_MIGRATION,
    SCHOOL_CERTIFICATION_CORE_MIGRATION,
    CAREER_MANAGER_CORE_MIGRATION,
    EMAIL_ASSISTANT_CORE_MIGRATION,
    PERSONAL_KNOWLEDGE_CORE_MIGRATION,
    EMAIL_STARRED_SUMMARIES_MIGRATION,
)


def migrate_application_database(path: Path | str) -> tuple[AppliedMigration, ...]:
    """Apply the globally ordered Personal Ops schema registry."""
    return MigrationRunner(path, APPLICATION_MIGRATIONS).run()


__all__ = ["APPLICATION_MIGRATIONS", "migrate_application_database"]
