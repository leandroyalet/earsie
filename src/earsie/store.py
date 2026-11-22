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

from .config import Config
from .model import ERROR, Finding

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
            if meta and text_lines:
                stage = "meta"
            elif stripped:
                text_lines.append(stripped)
                continue
            elif text_lines:
                stage = "meta"
                continue
            else:
                continue
        if stage == "meta":
            if meta:
                current.meta[meta.group(1)] = meta.group(2)
            elif stripped:
                stage = "notes"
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


def next_id(cfg: Config, prefix: str) -> str:
    """Allocate the next <PREFIX>-<NNN>. Numbers are never reused, even after deletion."""
    counters_path = cfg.root / _COUNTERS
    counters = json.loads(counters_path.read_text()) if counters_path.is_file() else {}
    in_use = [
        int(m.group(2))
        for e in load_all(cfg)[0]
        if (m := ID_RE.match(e.id)) and m.group(1) == prefix and m.group(3) is None
    ]
    number = max([counters.get(prefix, 0), *in_use]) + 1
    counters[prefix] = number
    counters_path.parent.mkdir(exist_ok=True)
    counters_path.write_text(json.dumps(counters, indent=2, sort_keys=True) + "\n")
    return f"{prefix}-{number:03d}"


def append_entry(
    cfg: Config, folder: str, feature: str, req_id: str, text: str, status: str = "draft"
) -> Path:
    path = cfg.requirements_dir / folder / f"{feature}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        body = path.read_text(encoding="utf-8").rstrip("\n") + "\n"
    else:
        body = f"# {feature.replace('-', ' ').capitalize()}\n"
    body += f"\n### {req_id}\n{text}\n\n- status: {status}\n"
    path.write_text(body, encoding="utf-8")
    return path
