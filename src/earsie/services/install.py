"""Putting the Claude Code skill in place, idempotently.

The skill goes to ~/.claude/skills/earsie/ (every project) or to a project's
.claude/skills/earsie/. A stamp file beside it records which earsie version
wrote it and the hash of what was written, so a later install can tell an
outdated copy (replace it) from one the user edited (leave it alone).
"""

from __future__ import annotations

import difflib
import hashlib
import json
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from .. import __version__
from ..storage.files import write_text_atomic

SKILL_DIR = Path(".claude") / "skills" / "earsie"
STAMP = ".earsie-install.json"

# SKILL.md as shipped by earlier earsie versions. Copies written before the
# stamp existed (earsie 0.1 'init') are recognised by these, so they count as
# outdated rather than edited.
PREVIOUS = frozenset(
    {
        "1f94b653c06e3780a82b0d42d80528649532f1fa3006bd3e390a01806cdcb18a",
        "412401e3492460019f49a29802307a3dd20ffa1726e0d191d1178ab47a155a99",
        "7f201593cf80a2f1ffb30bc9e922949f10f7b1ca05f2bd35e73646d3b305cde9",
        "8732c5fdc19dd7427436305bc8f6a615be775b3a657ea2356eff5af1c7ff4cf7",
        "9eb8da8e720c15c83a621eb0fd3275ac8877546b02b2c4326ab6770d88827e13",
        "ee4dffe7510cc4737abbd1c91d2be6cbcc60276a04669eff30e5e00137f286c9",
        "05013dd3730109a00527f4f1205987b97fe820c0a3a9cbcca90725f8b2227ede",  # 0.3.0
        "da3ad780e9e688c5c756d731bbd0006037536b5498fa187dbad37d56264095d4",  # 0.4.0
        "23b64bc338099c0f63fc6420666973b9467104bfcffb064034ba3820f290d730",  # 0.4.1
        "4004c6edba937c24f100eb206e52c0a834e6a9b09d36645aa955efc4c63e34aa",  # 0.5.0
    }
)

INSTALLED, UPDATED, UNCHANGED, REFUSED = "installed", "updated", "unchanged", "refused"


def packaged_skill() -> str:
    return (resources.files("earsie") / "skill" / "SKILL.md").read_text(encoding="utf-8")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def user_dir() -> Path:
    return Path.home() / SKILL_DIR


def project_dir(root: Path) -> Path:
    return root / SKILL_DIR


@dataclass
class Result:
    path: Path
    action: str
    detail: str = ""


def _stamp(folder: Path) -> dict:
    try:
        return json.loads((folder / STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(folder: Path, text: str) -> None:
    write_text_atomic(folder / "SKILL.md", text)
    stamp = {"version": __version__, "sha256": _sha(text)}
    write_text_atomic(folder / STAMP, json.dumps(stamp, indent=2) + "\n")


def state(folder: Path) -> tuple[str, str]:
    """("missing" | "current" | "outdated" | "edited", detail) for an installed skill."""
    skill = folder / "SKILL.md"
    if not skill.is_file():
        return "missing", ""
    current = skill.read_text(encoding="utf-8")
    if current == packaged_skill():
        return "current", __version__
    stamp = _stamp(folder)
    if stamp.get("sha256") == _sha(current):
        return "outdated", f"from earsie {stamp.get('version', '?')}"
    if not stamp and _sha(current) in PREVIOUS:
        return "outdated", "from an earlier earsie"
    return "edited", "changed since earsie wrote it" if stamp else "not written by earsie install"


def install(folder: Path, force: bool = False) -> Result:
    new = packaged_skill()
    skill = folder / "SKILL.md"
    status, detail = state(folder)
    if status == "missing":
        _write(folder, new)
        return Result(skill, INSTALLED, __version__)
    if status == "current":
        if _stamp(folder).get("sha256") != _sha(new):
            _write(folder, new)
        return Result(skill, UNCHANGED, __version__)
    if status == "outdated" or force:
        _write(folder, new)
        return Result(skill, UPDATED, f"{detail or 'replaced'} -> {__version__}")
    current = skill.read_text(encoding="utf-8")
    changed = sum(
        1
        for line in difflib.unified_diff(current.splitlines(), new.splitlines(), lineterm="")
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    )
    return Result(
        skill,
        REFUSED,
        f"{detail}; {changed} lines differ from earsie {__version__}. "
        "Keep your copy, or run again with --force to replace it",
    )
