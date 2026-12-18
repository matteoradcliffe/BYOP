from __future__ import annotations

import os
import tempfile
from pathlib import Path


def resolve_external_env_file(configured: str | Path, project_root: Path) -> Path:
    path = Path(configured).expanduser()
    if not path.is_absolute():
        raise ValueError("External env file path must be absolute")
    resolved = path.resolve()
    root = project_root.resolve()
    if resolved == root or root in resolved.parents:
        raise ValueError("Secrets must be stored outside the Git repository")
    if any(part.casefold().startswith("onedrive") for part in resolved.parts):
        raise ValueError("Secrets must be stored outside OneDrive")
    if not resolved.is_file():
        raise ValueError("External env file does not exist or is not a file")
    return resolved


def update_env_values(env_file: Path, values: dict[str, str]) -> None:
    """Atomically replace selected values without logging their contents."""
    original = env_file.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in original else "\n"
    trailing_newline = original.endswith(("\n", "\r"))
    lines = original.splitlines()
    found: set[str] = set()
    updated: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key not in values:
            updated.append(line)
            continue
        if key in found:
            raise ValueError(f"External env file contains duplicate {key} entries")
        updated.append(f"{key}={values[key]}")
        found.add(key)
    for key, value in values.items():
        if key not in found:
            updated.append(f"{key}={value}")
    document = newline.join(updated) + (newline if trailing_newline or updated else "")

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=env_file.parent,
            prefix=f".{env_file.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            os.chmod(temporary_path, 0o600)
            temporary.write(document)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, env_file)
        os.chmod(env_file, 0o600)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


__all__ = ["resolve_external_env_file", "update_env_values"]
