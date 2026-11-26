"""Check the built wheel and sdist: expected files only, LF line endings, py.typed present.

Usage: python scripts/check_dist.py dist/
"""

from __future__ import annotations

import sys
import tarfile
import zipfile
from pathlib import Path

PACKAGE = "mailblaze_transactional"
FORBIDDEN_PARTS = (
    "__pycache__",
    ".pyc",
    ".git",
    ".venv",
    ".DS_Store",
    ".coverage",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".egg-info",
    "scripts/",
    ".github",
)
TEXT_SUFFIXES = (
    ".py",
    ".md",
    ".toml",
    ".json",
    ".typed",
    ".txt",
    "LICENSE",
    "METADATA",
    "WHEEL",
    "RECORD",
    "PKG-INFO",
)


def _check_text(name: str, data: bytes, problems: list[str]) -> None:
    if name.endswith(TEXT_SUFFIXES) and b"\r" in data:
        problems.append(f"{name}: contains CR line endings")


def check_wheel(path: Path, problems: list[str]) -> list[str]:
    with zipfile.ZipFile(path) as wheel:
        names = wheel.namelist()
        for name in names:
            _check_text(name, wheel.read(name), problems)
    if f"{PACKAGE}/py.typed" not in names:
        problems.append(f"{path.name}: py.typed is missing")
    for name in names:
        top = name.split("/", 1)[0]
        if top != PACKAGE and not top.endswith(".dist-info"):
            problems.append(f"{path.name}: unexpected file {name}")
    return names


def check_sdist(path: Path, problems: list[str]) -> list[str]:
    with tarfile.open(path) as sdist:
        members = [m for m in sdist.getmembers() if m.isfile()]
        names = [m.name for m in members]
        for member in members:
            handle = sdist.extractfile(member)
            if handle is None:
                problems.append(f"{member.name}: could not be read")
                continue
            _check_text(member.name, handle.read(), problems)
    root = names[0].split("/", 1)[0]
    required = [
        "pyproject.toml",
        "README.md",
        "LICENSE",
        "CHANGELOG.md",
        "SECURITY.md",
        f"src/{PACKAGE}/__init__.py",
        f"src/{PACKAGE}/py.typed",
        "PKG-INFO",
    ]
    for item in required:
        if f"{root}/{item}" not in names:
            problems.append(f"{path.name}: {item} is missing")
    return names


def main(directory: str) -> int:
    problems: list[str] = []
    dist = Path(directory)
    wheels = sorted(dist.glob("*.whl"))
    sdists = sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        print(f"expected one wheel and one sdist in {dist}", file=sys.stderr)
        return 1
    listing = check_wheel(wheels[0], problems) + check_sdist(sdists[0], problems)
    for name in listing:
        # The build backend always copies the root .gitignore into the sdist.
        if name.count("/") == 1 and name.endswith("/.gitignore"):
            continue
        if any(part in name for part in FORBIDDEN_PARTS):
            problems.append(f"unexpected file {name}")
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(f"{wheels[0].name} and {sdists[0].name} look good")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "dist"))
