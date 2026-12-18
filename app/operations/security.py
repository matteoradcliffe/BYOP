from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


SECRET_PATTERNS = (
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("bearer token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+\-/]{20,}")),
    ("Discord webhook", re.compile(r"https://(?:discord(?:app)?\.com)/api/webhooks/\d+/[A-Za-z0-9_-]+", re.I)),
    ("assigned secret", re.compile(r"(?i)^\s*(?:API_KEY|CLIENT_SECRET|ACCESS_TOKEN|REFRESH_TOKEN|DISCORD_BOT_TOKEN|PASSWORD)\s*=\s*['\"]?[A-Za-z0-9._~+\-/]{20,}['\"]?\s*$")),
)


@dataclass(frozen=True, slots=True)
class SecurityFinding:
    path: str
    line: int
    kind: str


def scan_tracked_files(root: Path) -> tuple[SecurityFinding, ...]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True)
    paths = [item.decode("utf-8", "surrogateescape") for item in result.stdout.split(b"\0") if item]
    findings: list[SecurityFinding] = []
    for relative in paths:
        path = root / relative
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if relative.replace("\\", "/").startswith("tests/"):
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            if path.name == ".env.example" and line.rstrip().endswith("="):
                continue
            for kind, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(SecurityFinding(relative.replace("\\", "/"), line_number, kind))
    return tuple(findings)


def git_safety(root: Path) -> tuple[str, ...]:
    probes = (".env", "secrets/example.json", "tokens/token.json", "data/runtime.db", "backups/personal_ops_test.db", "logs/personal_ops.log", "uploads/temp.tmp", "__pycache__/x.pyc")
    failures = []
    for probe in probes:
        result = subprocess.run(["git", "check-ignore", "--quiet", probe], cwd=root)
        if result.returncode != 0:
            failures.append(probe)
    return tuple(failures)
