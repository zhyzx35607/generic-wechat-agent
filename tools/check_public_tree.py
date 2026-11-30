"""Portable public checkout gate for CI; reports locations, never matching values."""

import re
import subprocess
from pathlib import Path

ENV_EXAMPLES = {".env.example", ".env.sample", ".env.template"}
KEY_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".jks"}
PRIVATE_FILES = {
    "credentials.json", "secrets.json", "authorized_keys",
    "project.private.config.json", "id_ed25519", "id_rsa",
}
RULES = {
    "private key": re.compile(r"-{5}BEGIN [A-Z ]*PRIVATE KEY-{5}"),
    "API secret": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{24,}\b"),
    "GitHub secret": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    "AWS secret": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "database credentials": re.compile(r"(?:postgres(?:ql)?|mysql|mariadb|mongodb|redis)://[^\s/:@]+:[^\s/@]{4,}@"),
    "WeChat app ID": re.compile(r"\bwx[a-f0-9]{16}\b"),
    "local workstation path": re.compile(r"\b[A-Za-z]:\\(?:Users|project)\\[^\s]+", re.I),
}


def scan(root: Path) -> list[str]:
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root
    ).decode().split("\0")
    findings = []
    for relative in filter(None, dict.fromkeys(files)):
        path = root / relative
        if not path.is_file():
            continue
        if (
            (path.name.startswith(".env") and path.name not in ENV_EXAMPLES)
            or path.name in PRIVATE_FILES
            or path.suffix in KEY_SUFFIXES
        ):
            findings.append(f"{relative}: private file")
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(content.splitlines(), 1):
            findings.extend(f"{relative}:{number}: {rule}" for rule, pattern in RULES.items() if pattern.search(line))
    return findings


if __name__ == "__main__":
    findings = scan(Path(__file__).resolve().parents[1])
    for finding in findings:
        print(finding)
    print(f"Public checkout gate: {len(findings)} findings")
    raise SystemExit(bool(findings))
