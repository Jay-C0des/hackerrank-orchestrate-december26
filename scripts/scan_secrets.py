"""Pre-submission secret scan.

Fails when key-like strings appear anywhere in the repository that is about to be
packaged. The detection patterns are assembled from fragments so this file does
not match itself, and obvious placeholders (``changeme``, ``${VAR}``, ``<...>``)
are ignored so ``.env.example`` can document what a key would look like.

Usage::

    python scripts/scan_secrets.py
    python scripts/scan_secrets.py --root .

Exit codes: 0 clean, 1 findings, 2 usage error.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    # Supplied kickoff inputs are not ours to edit and are not packaged.
    "dataset",
}
SKIP_SUFFIXES = {
    ".pyc", ".pyo", ".zip", ".sqlite", ".sqlite3", ".db",
    ".mp4", ".mov", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf",
}
MAX_SCAN_BYTES = 2 * 1024 * 1024

# Assembled from fragments on purpose: see module docstring.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("provider-key", re.compile(r"(?<![A-Za-z0-9])" + "s" + "k-" + r"[A-Za-z0-9_\-]{16,}")),
    ("aws-access-key", re.compile(r"\b" + "AK" + "IA" + r"[0-9A-Z]{16}\b")),
    ("private-key", re.compile(r"-" * 5 + r"BEGIN [A-Z ]*PRIVATE KEY" + "-" * 5)),
    ("github-token", re.compile(r"\b" + "gh" + "p_[A-Za-z0-9]{30,}")),
    ("slack-token", re.compile(r"\b" + "xo" + "x[baprs]-[A-Za-z0-9-]{10,}")),
    (
        "assigned-credential",
        re.compile(
            r"(?i)\b([a-z0-9_]*(?:pass" + r"word|passwd|sec" + r"ret|api[_-]?key|"
            r"access[_-]?token|auth[_-]?token|bearer)[a-z0-9_]*)\s*[=:]\s*['\"]?([^\s'\"]{6,})"
        ),
    ),
]

PLACEHOLDER = re.compile(
    r"^(changeme|change-me|replace[-_]?me|your[-_]|<.*>|\$\{.*\}|%.*%|x{4,}|\.\.\.|none|null|redacted|"
    r"example.*|placeholder.*|todo.*)$",
    re.IGNORECASE,
)


def is_placeholder(value: str) -> bool:
    text = value.strip().strip("'\"")
    return bool(PLACEHOLDER.match(text))


def iter_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        resolved = path.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            # Symlink pointing out of the tree: never follow it.
            continue
        yield path


def scan_file(path: Path) -> list[tuple[int, str, str]]:
    findings: list[tuple[int, str, str]] = []
    try:
        if path.stat().st_size > MAX_SCAN_BYTES:
            return findings
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return findings
    for number, line in enumerate(text.splitlines(), start=1):
        for name, pattern in PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            value = match.group(2) if match.lastindex and match.lastindex >= 2 else match.group(0)
            if name == "assigned-credential" and is_placeholder(value):
                continue
            # Mask the match before printing so the scan cannot leak the secret
            # into a terminal, log file or chat transcript.
            masked = line.strip().replace(match.group(0), match.group(0)[:4] + "***", 1)
            findings.append((number, name, masked[:120]))
            break
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail if key-like strings are in the repo")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2

    total = 0
    for path in iter_files(root):
        for number, kind, preview in scan_file(path):
            total += 1
            relative = path.relative_to(root).as_posix()
            # Preview is the matched line with the value partly masked.
            print(f"{relative}:{number}: {kind}: {preview[:60]}...")

    if total:
        print(f"\nFAIL {total} potential secret(s) found. Remove or redact them before packaging.")
        return 1
    print("OK no key-like strings found (dataset/, .git/, caches and binaries were skipped)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
