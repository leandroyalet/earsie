"""Read and write requirement entries in Markdown feature files.

### PLAT-001
When <trigger>, the platform shall <response>.

- status: draft
- source: ENG-123 @ 3f9a1c2

Free-form notes, ignored by the checker.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..core.model import ERROR, REQUIREMENT_ID_RE, Finding
from ..core.sections import fenced_blocks
from .config import Config
from .files import write_atomic, write_text_atomic

STATUSES = ("draft", "approved", "deprecated")
ID_RE = REQUIREMENT_ID_RE
SOURCE_RE = re.compile(r"^([A-Z][A-Z0-9]*-\d+)\s*@\s*([0-9a-f]{7,64})$")
FEATURE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_META = re.compile(r"^-\s+(status|source):\s*(.*?)\s*$")
_APPROVED = re.compile(r"^approved\s*@\s*([0-9a-f]{7,64})$")
_COUNTERS = Path(".earsie") / "ids.json"


class StoreError(Exception):
    """A requirements file or the ID counters cannot be read."""


def read_lines(path: Path) -> tuple[list[str], str]:
    """(lines, newline). Every reader and writer splits a file the same way:
    on "\n" only, so line numbers always agree, and CRLF files stay CRLF."""
    try:
        raw = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as e:
        raise StoreError(f"{path} is not UTF-8 text ({e.reason} at byte {e.start})") from e
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n").split("\n"), newline


def write_lines(path: Path, lines: list[str], newline: str = "\n") -> None:
    write_atomic(path, newline.join(lines).encode("utf-8"))


@dataclass
class Entry:
    id: str
    file: Path
    line: int
    text: str = ""
    meta: dict[str, str] = field(default_factory=dict)
    meta_lines: dict[str, int] = field(default_factory=dict)
    text_end: int = 0
    end: int = 0  # last line of the entry, including its notes
    approved_hash: str | None = None  # from "- status: approved @ <hash>"

    @property
    def source(self) -> tuple[str, str] | None:
        """(issue ID, recorded content hash), if the entry has a well-formed source."""
        m = SOURCE_RE.match(self.meta.get("source", ""))
        return (m.group(1), m.group(2)) if m else None


@dataclass
class FileProblem:
    file: Path
    line: int
    finding: Finding


def parse_file(path: Path) -> tuple[list[Entry], list[FileProblem]]:
    entries: list[Entry] = []
    problems: list[FileProblem] = []
    current: Entry | None = None
    text_lines: list[str] = []
    stage = "text"  # text -> meta -> notes

    def close() -> None:
        if current is not None:
            current.text = " ".join(" ".join(text_lines).split())

    lines, _ = read_lines(path)
    if lines and lines[-1] == "":
        lines.pop()  # the newline at the end of the file
    if lines:
        lines[0] = lines[0].removeprefix("\ufeff")
    in_fence = {n for start, end in fenced_blocks(lines).items() for n in range(start, end + 1)}
    lineno = 0
    for lineno, line in enumerate(lines, 1):
        if lineno - 1 not in in_fence and (h := _HEADING.match(line)):
            if current is not None:
                current.end = lineno - 1
            close()
            current, text_lines, stage = None, [], "text"
            if len(h.group(1)) == 3:
                if ID_RE.match(h.group(2)):
                    current = Entry(h.group(2), path, lineno)
                    entries.append(current)
                else:
                    problems.append(
                        FileProblem(
                            path,
                            lineno,
                            Finding(
                                "format-id",
                                ERROR,
                                f"'### {h.group(2)}' is not a requirement ID such as "
                                "PLAT-001 or ENG-123.1; level-3 headings are reserved for IDs.",
                            ),
                        )
                    )
            continue
        if current is None or stage == "notes":
            continue
        stripped = line.strip()
        meta = _META.match(stripped)
        if stage == "text":
            if meta:
                stage = "meta"
            elif stripped:
                text_lines.append(stripped)
                current.text_end = lineno
                continue
            elif text_lines:
                stage = "meta"
                continue
            else:
                continue
        if stage == "meta":
            if meta:
                key, value = meta.groups()
                if key == "status" and (approved := _APPROVED.match(value)):
                    value, current.approved_hash = "approved", approved.group(1)
                current.meta[key] = value
                current.meta_lines[key] = lineno
            elif stripped:
                stage = "notes"
    if current is not None:
        current.end = lineno
    close()
    return entries, problems


def requirement_files(cfg: Config) -> list[Path]:
    """Every .md file under requirements/, except READMEs, which describe the repo."""
    if not cfg.requirements_dir.is_dir():
        return []
    return sorted(p for p in cfg.requirements_dir.rglob("*.md") if p.name.lower() != "readme.md")


def load_all(cfg: Config) -> tuple[list[Entry], list[FileProblem]]:
    entries: list[Entry] = []
    problems: list[FileProblem] = []
    for path in requirement_files(cfg):
        e, p = parse_file(path)
        entries += e
        problems += p
    return entries, problems


def next_id(cfg: Config, key: str, derived: bool = False) -> str:
    """Allocate the next ID. Numbers are never reused, even after deletion.

    `key` is a component prefix (giving PLAT-001) or, with `derived`, an issue
    ID (giving ENG-123.1).
    """
    in_use = []
    for e in load_all(cfg)[0]:
        m = ID_RE.match(e.id)
        if derived and m.group(3) is not None and f"{m.group(1)}-{m.group(2)}" == key:
            in_use.append(int(m.group(3)))
        elif not derived and m.group(3) is None and m.group(1) == key:
            in_use.append(int(m.group(2)))
    number = allocate(cfg, key, in_use)
    return f"{key}.{number}" if derived else f"{key}-{number:03d}"


def allocate(cfg: Config, counter: str, in_use: list[int]) -> int:
    """The next number for a counter in .earsie/ids.json, above every number in use."""
    counters_path = cfg.root / _COUNTERS
    counters = {}
    if counters_path.is_file():
        try:
            counters = json.loads(counters_path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise StoreError(
                f"{counters_path} is not valid JSON ({e}); fix it by hand so no ID is reused"
            ) from e
        if not isinstance(counters, dict) or not all(isinstance(v, int) for v in counters.values()):
            raise StoreError(f"{counters_path} must map names to numbers; fix it by hand")
    number = max([counters.get(counter, 0), *in_use]) + 1
    counters[counter] = number
    write_text_atomic(counters_path, json.dumps(counters, indent=2, sort_keys=True) + "\n")
    return number


def append_entry(
    cfg: Config,
    folder: str,
    feature: str,
    req_id: str,
    text: str,
    status: str = "draft",
    source: str | None = None,
) -> Path:
    path = cfg.requirements_dir / folder / f"{feature}.md"
    block = [f"### {req_id}", text, "", f"- status: {status}"]
    if source:
        block.append(f"- source: {source}")
    _append_block(path, feature, block)
    return path


def _append_block(path: Path, feature: str, block: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        lines, newline = read_lines(path)
        while lines and not lines[-1].strip():
            lines.pop()
    else:
        lines, newline = [f"# {feature.replace('-', ' ').capitalize()}"], "\n"
    write_lines(path, [*lines, "", *block, ""], newline)


def set_meta(entry: Entry, key: str, value: str) -> None:
    """Rewrite one metadata line of an entry in its file, adding it if absent."""
    lines, newline = read_lines(entry.file)
    new = f"- {key}: {value}"
    if key in entry.meta_lines:
        lines[entry.meta_lines[key] - 1] = new
    elif entry.meta_lines:
        lines.insert(max(entry.meta_lines.values()), new)
    else:
        # After the sentence, or after the heading of an entry that has none.
        at = entry.text_end or entry.line
        lines[at:at] = ["", new]
    write_lines(entry.file, lines, newline)
    entry.meta[key] = value


def replace_text(entry: Entry, text: str) -> None:
    """Put `text` in place of an entry's sentence. The heading, the metadata,
    the notes and the rest of the file are kept as they are."""
    lines, newline = read_lines(entry.file)
    if entry.text_end:
        start = entry.line  # the line after the heading, counted from 0
        while start < entry.text_end and not lines[start].strip():
            start += 1
        lines[start : entry.text_end] = [text]
    else:
        follows = entry.line < len(lines) and lines[entry.line].strip()
        lines[entry.line : entry.line] = [text, ""] if follows else [text]
    write_lines(entry.file, lines, newline)


def move_entry(cfg: Config, entry: Entry, folder: str, feature: str) -> Path:
    """Move an entry, with its metadata and notes, to another feature file. The ID is kept."""
    target = cfg.requirements_dir / folder / f"{feature}.md"
    if target.resolve() == entry.file.resolve():
        return target
    lines, newline = read_lines(entry.file)
    block = lines[entry.line - 1 : entry.end]
    while block and not block[-1].strip():
        block.pop()
    # Blank lines are tidied only where the entry was; the rest of the file is kept.
    before, after = lines[: entry.line - 1], lines[entry.end :]
    while before and not before[-1].strip():
        before.pop()
    while after and not after[0].strip():
        after.pop(0)
    write_lines(entry.file, [*before, "", *after] if after else [*before, ""], newline)
    _append_block(target, feature, block)
    return target
