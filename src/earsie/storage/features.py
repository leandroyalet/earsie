"""Gherkin feature files beside the requirement files: requirements/<component>/<name>.feature."""

from __future__ import annotations

import re
from pathlib import Path

from ..core.gherkin import APPROVED_PREFIX, APPROVED_TAG_RE, DRAFT_TAG, FeatureFile, parse
from .config import Config
from .requirements import read_lines, write_lines

_DRAFT = re.compile(rf"(?<!\S){re.escape(DRAFT_TAG)}(?!\S)[ \t]*")
_APPROVED = re.compile(rf"{APPROVED_TAG_RE.pattern}[ \t]*")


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


def stamp_approved(path: Path, stamps: list[tuple[list[int], int, str]]) -> None:
    """Mark scenarios approved. `stamps` holds (tag lines, Scenario line, hash),
    lines counted from 1. Each tag line loses @draft and any earlier
    @approved-<hash>; @approved-<hash> goes at the end of the last tag line above
    the Scenario line (before a comment), or on a new line above it if there is
    none. Other tags, comments, line endings and the rest of the file are kept."""
    lines, newline = read_lines(path)
    for tag_lines, header, digest in sorted(stamps, key=lambda s: s[1], reverse=True):
        stamp = f"{APPROVED_PREFIX}{digest}"
        last = max((n for n in tag_lines if n < header), default=None)
        for n in sorted(tag_lines, reverse=True):
            if n != last:
                _strip_approval_tags(lines, n)
                continue
            code, rest = _split_comment(lines[n - 1])
            code = _APPROVED.sub("", _DRAFT.sub("", code))
            lines[n - 1] = f"{code.rstrip()} {stamp}" if code.strip() else _indent(code) + stamp
            lines[n - 1] += rest
        if last is None:
            lines.insert(header - 1, _indent(lines[header - 1]) + stamp)
    write_lines(path, lines, newline)


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _split_comment(line: str) -> tuple[str, str]:
    """(tags, comment): the comment keeps the space before its '#'."""
    comment = re.search(r"(?:^|\s)#", line)
    return (line[: comment.start()], line[comment.start() :]) if comment else (line, "")


def _strip_approval_tags(lines: list[str], n: int) -> None:
    """Remove @draft and @approved-<hash> from tag line n (1-based); drop it if empty."""
    line = lines[n - 1]
    code, rest = _split_comment(line)
    code = _APPROVED.sub("", _DRAFT.sub("", code))
    if code.strip():
        lines[n - 1] = code.rstrip() + rest
    elif rest.strip():
        lines[n - 1] = _indent(line) + rest.strip()
    else:
        del lines[n - 1]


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
