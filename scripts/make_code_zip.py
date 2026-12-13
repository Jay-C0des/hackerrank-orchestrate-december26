"""Build ``code.zip`` from ``code/`` only, then verify the archive.

Guarantees:

* only files under ``code/`` are packaged -- no ``dataset/``, ``output.csv``,
  ``.git``, credentials or virtual environments;
* member paths are relative, contain no ``..`` and no drive letters;
* the archive is reopened and listed so a silent packaging failure is visible;
* the run command's required files (``main.py``, ``README.md``,
  ``requirements.txt``) must be present.

Usage::

    python scripts/make_code_zip.py
    python scripts/make_code_zip.py --out code.zip
"""
from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "code"
DEFAULT_OUT = ROOT / "code.zip"

SKIP_DIR_NAMES = {"__pycache__", ".venv", "venv", ".git", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dataset"}
SKIP_FILE_NAMES = {".env", "output.csv", ".DS_Store", "Thumbs.db"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".log"}
REQUIRED_MEMBERS = {"main.py", "README.md", "requirements.txt"}


def iter_members(source: Path):
    """Yield ``(path, arcname)`` for every file that may be packaged."""
    for path in sorted(source.rglob("*")):
        if path.is_dir():
            continue
        relative = path.relative_to(source)
        if any(part in SKIP_DIR_NAMES for part in relative.parts):
            continue
        if path.name in SKIP_FILE_NAMES or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        yield path, PurePosixPath(*relative.parts).as_posix()


def unsafe_member(name: str) -> str | None:
    """Return a reason when an archive member path is unsafe."""
    if not name or name.startswith("/") or name.startswith("\\"):
        return "absolute or empty path"
    if ":" in name.split("/")[0]:
        return "drive-letter path"
    if "\\" in name:
        return "backslash path separator"
    if any(part in ("..", ".") for part in PurePosixPath(name).parts):
        return "traversal component"
    return None


def build(out_path: Path) -> int:
    if not SOURCE_DIR.is_dir():
        print(f"missing source directory: {SOURCE_DIR}", file=sys.stderr)
        return 2

    members = list(iter_members(SOURCE_DIR))
    if not members:
        print("nothing to package", file=sys.stderr)
        return 2

    names = {arcname for _path, arcname in members}
    missing = REQUIRED_MEMBERS - names
    if missing:
        print(f"missing required files in code/: {sorted(missing)}", file=sys.stderr)
        return 2

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, arcname in members:
            reason = unsafe_member(arcname)
            if reason:
                print(f"refusing to package {arcname}: {reason}", file=sys.stderr)
                return 2
            archive.write(path, arcname)

    # Reopen: verify integrity, re-check member paths, print the listing.
    with zipfile.ZipFile(out_path, "r") as archive:
        bad = archive.testzip()
        if bad is not None:
            print(f"corrupt member: {bad}", file=sys.stderr)
            return 1
        infos = sorted(archive.infolist(), key=lambda info: info.filename)
        print(f"{out_path.name}: {len(infos)} files, {out_path.stat().st_size} bytes")
        for info in infos:
            reason = unsafe_member(info.filename)
            if reason:
                print(f"UNSAFE {info.filename}: {reason}", file=sys.stderr)
                return 1
            print(f"  {info.filename}  ({info.file_size} bytes)")

    report = ROOT / "code" / "evaluation" / "evaluation.md"
    if not report.exists() or report.stat().st_size == 0:
        print("warning: code/evaluation/evaluation.md is missing or empty (required in the zip)")
    usage = ROOT / "code" / "evaluation" / "usage_report.md"
    if not usage.exists() or usage.stat().st_size == 0:
        print("warning: code/evaluation/usage_report.md is missing or empty (required in the zip)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Package code/ as code.zip")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    return build(Path(args.out).resolve())


if __name__ == "__main__":
    raise SystemExit(main())
