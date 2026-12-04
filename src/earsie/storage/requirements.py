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

from ..core.model import ERROR, Finding
from .config import Config

STATUSES = ("draft", "approved", "deprecated")
ID_RE = re.compile(r"^([A-Z][A-Z0-9]*)-(\d+)(?:\.(\d+))?$")
SOURCE_RE = re.compile(r"^([A-Z][A-Z0-9]*-\d+)\s*@\s*([0-9a-f]{7,64})$")
FEATURE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_META = re.compile(r"^-\s+(status|source):\s*(.*?)\s*$")
_COUNTERS = Path(".earsie") / "ids.json"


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

    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if h := _HEADING.match(line):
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
                current.meta[meta.group(1)] = meta.group(2)
                current.meta_lines[meta.group(1)] = lineno
            elif stripped:
                stage = "notes"
    if current is not None:
        current.end = lineno
    close()
    return entries, problems


def requirement_files(cfg: Config) -> list[Path]:
    if not cfg.requirements_dir.is_dir():
        return []
    return sorted(cfg.requirements_dir.rglob("*.md"))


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
    counters = json.loads(counters_path.read_text()) if counters_path.is_file() else {}
    number = max([counters.get(counter, 0), *in_use]) + 1
    counters[counter] = number
    counters_path.parent.mkdir(exist_ok=True)
    counters_path.write_text(json.dumps(counters, indent=2, sort_keys=True) + "\n")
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
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        body = path.read_text(encoding="utf-8").rstrip("\n") + "\n"
    else:
        body = f"# {feature.replace('-', ' ').capitalize()}\n"
    body += f"\n### {req_id}\n{text}\n\n- status: {status}\n"
    if source:
        body += f"- source: {source}\n"
    path.write_text(body, encoding="utf-8")
    return path


def set_meta(entry: Entry, key: str, value: str) -> None:
    """Rewrite one metadata line of an entry in its file, adding it if absent."""
    lines = entry.file.read_text(encoding="utf-8").split("\n")
    new = f"- {key}: {value}"
    if key in entry.meta_lines:
        lines[entry.meta_lines[key] - 1] = new
    elif entry.meta_lines:
        lines.insert(max(entry.meta_lines.values()), new)
    else:
        lines[entry.text_end : entry.text_end] = ["", new]
    entry.file.write_text("\n".join(lines), encoding="utf-8")
    entry.meta[key] = value


def move_entry(cfg: Config, entry: Entry, folder: str, feature: str) -> Path:
    """Move an entry, with its metadata and notes, to another feature file. The ID is kept."""
    target = cfg.requirements_dir / folder / f"{feature}.md"
    if target.resolve() == entry.file.resolve():
        return target
    lines = entry.file.read_text(encoding="utf-8").split("\n")
    block = "\n".join(lines[entry.line - 1 : entry.end]).strip("\n")
    rest = "\n".join(lines[: entry.line - 1] + lines[entry.end :])
    entry.file.write_text(re.sub(r"\n{3,}", "\n\n", rest).rstrip("\n") + "\n", encoding="utf-8")

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        body = target.read_text(encoding="utf-8").rstrip("\n") + "\n"
    else:
        body = f"# {feature.replace('-', ' ').capitalize()}\n"
    target.write_text(f"{body}\n{block}\n", encoding="utf-8")
    return target
