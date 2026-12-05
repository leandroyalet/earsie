"""Gherkin feature files beside the requirement files: requirements/<component>/<name>.feature."""

from __future__ import annotations

import re
from pathlib import Path

from ..core.gherkin import DRAFT_TAG, FeatureFile, parse
from .config import Config
from .requirements import read_lines, write_lines

_DRAFT = re.compile(rf"(?<!\S){re.escape(DRAFT_TAG)}(?!\S)[ \t]*")


def files(cfg: Config) -> list[Path]:
    if not cfg.requirements_dir.is_dir():
        return []
    return sorted(cfg.requirements_dir.rglob("*.feature"))


def load(path: Path) -> FeatureFile:
    lines, _ = read_lines(path)  # a BOM is removed by the parser
    return parse("\n".join(lines))


def load_all(cfg: Config) -> list[tuple[Path, FeatureFile]]:
    return [(p, load(p)) for p in files(cfg)]


def remove_draft_tags(path: Path, lines_with_tags: set[int]) -> None:
    """Remove @draft from the given tag lines (1-based); drop lines left empty.

    Only the @draft tag and the space after it are removed: other tags, a
    trailing comment, line endings and every other line stay as they are.
    """
    lines, newline = read_lines(path)
    for n in sorted(lines_with_tags, reverse=True):
        line = lines[n - 1]
        comment = re.search(r"(?:^|\s)#", line)
        code, rest = (line[: comment.start()], line[comment.start() :]) if comment else (line, "")
        if DRAFT_TAG not in code.split():
            continue
        code = _DRAFT.sub("", code)
        if code.strip():
            lines[n - 1] = code.rstrip() + rest
        elif rest.strip():
            lines[n - 1] = line[: len(line) - len(line.lstrip())] + rest.strip()
        else:
            del lines[n - 1]
    write_lines(path, lines, newline)


def append_scenarios(path: Path, feature_title: str, block: list[str]) -> bool:
    """Add scenario lines at the end of a feature file, after one blank line.
    A missing file is created with a Feature line. True if it was created."""
    if path.is_file():
        lines, newline = read_lines(path)
        while lines and not lines[-1].strip():
            lines.pop()
        created = False
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines, newline, created = [f"Feature: {feature_title}"], "\n", True
    write_lines(path, [*lines, "", *block, ""], newline)
    return created


def replace_lines(path: Path, start: int, end: int, block: list[str]) -> None:
    """Put `block` in place of lines start..end (1-based, inclusive). Line
    endings and every other line stay as they are."""
    lines, newline = read_lines(path)
    lines[start - 1 : end] = block
    write_lines(path, lines, newline)
