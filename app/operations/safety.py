from __future__ import annotations

from pathlib import Path


def require_isolated_database(candidate: Path | str, production: Path | str) -> None:
    candidate_path = Path(candidate).resolve()
    production_path = Path(production).resolve()
    if candidate_path == production_path:
        raise RuntimeError("Sample/test mode refused the configured production database")
    if candidate_path.parent == production_path.parent and candidate_path.name == production_path.name:
        raise RuntimeError("Sample/test database is not isolated from production")


__all__ = ["require_isolated_database"]
