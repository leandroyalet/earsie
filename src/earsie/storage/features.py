"""Gherkin feature files beside the requirement files: requirements/<component>/<name>.feature."""

from __future__ import annotations

from pathlib import Path

from ..core.gherkin import DRAFT_TAG, FeatureFile, parse
from .config import Config


def files(cfg: Config) -> list[Path]:
    if not cfg.requirements_dir.is_dir():
        return []
    return sorted(cfg.requirements_dir.rglob("*.feature"))


def load(path: Path) -> FeatureFile:
    return parse(path.read_text(encoding="utf-8"))


def load_all(cfg: Config) -> list[tuple[Path, FeatureFile]]:
    return [(p, load(p)) for p in files(cfg)]


def remove_draft_tags(path: Path, lines_with_tags: set[int]) -> None:
    """Remove @draft from the given tag lines (1-based); drop lines left empty."""
    lines = path.read_text(encoding="utf-8").split("\n")
    for n in sorted(lines_with_tags, reverse=True):
        line = lines[n - 1]
        tags = line.split()
        if DRAFT_TAG not in tags:
            continue
        kept = [t for t in tags if t != DRAFT_TAG]
        if kept:
            indent = line[: len(line) - len(line.lstrip())]
            lines[n - 1] = indent + " ".join(kept)
        else:
            del lines[n - 1]
    path.write_text("\n".join(lines), encoding="utf-8")
