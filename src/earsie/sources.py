"""Snapshots of issues imported from a tracker.

The latest snapshot of an issue is `<sources_dir>/linear/ENG-123.json`. When the
issue's title or description changes, the previous snapshot is kept beside it
as `ENG-123@<hash>.json` so the change can be shown later.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from .config import Config

TRACKER = "linear"
ISSUE_RE = re.compile(r"^([A-Z][A-Z0-9]*)-\d+$")
SHORT_HASH = 7

CURRENT = "current"
CHANGED = "changed"
MISSING = "snapshot-missing"


class SourceError(Exception):
    pass


@dataclass
class Snapshot:
    identifier: str
    title: str
    description: str
    state: str | None
    labels: list[str]
    url: str | None
    updated_at: str | None
    fetched_at: str
    hash: str

    @property
    def short_hash(self) -> str:
        return self.hash[:SHORT_HASH]

    def content(self) -> str:
        return f"{self.title}\n\n{self.description}".rstrip() + "\n"


SECTION_TITLE = "Requirements (EARS)"
_SECTION = re.compile(rf"^#{{1,6}}[ \t]+{re.escape(SECTION_TITLE)}[ \t]*$", re.M)
_ANY_HEADING = re.compile(r"^#{1,6}[ \t]+\S", re.M)


def strip_section(description: str) -> str:
    """The description without the requirements section that `earsie export` writes."""
    text = description.replace("\r\n", "\n")
    m = _SECTION.search(text)
    if not m:
        return text
    following = _ANY_HEADING.search(text, m.end())
    parts = [text[: m.start()].rstrip(), text[following.start() :].strip() if following else ""]
    return "\n\n".join(p for p in parts if p)


def render_section(requirements: list[tuple[str, str]]) -> str:
    lines = [f"## {SECTION_TITLE}", ""]
    # A plain numbered list: the full ID would make the tracker link the issue to itself.
    lines += [f"{n}. {text}" for n, (_, text) in enumerate(requirements, 1)]
    return "\n".join(lines) + "\n"


def with_section(description: str, section: str) -> str:
    """The description with its requirements section replaced, or added at the end."""
    base = strip_section(description).strip()
    return (f"{base}\n\n" if base else "") + section.strip() + "\n"


def content_hash(title: str, description: str) -> str:
    """Hash of what a requirement is written from: the title and description.

    The exported requirements section is left out, so publishing requirements
    back to an issue does not make them look out of date.
    """
    body = "\n".join(line.rstrip() for line in strip_section(description).strip().split("\n"))
    return hashlib.sha256(f"{title.strip()}\n\n{body}".encode()).hexdigest()


def parse_payload(text: str) -> list[dict]:
    """Accept one issue object, a list of them, or {"issues": [...]} / {"nodes": [...]}."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise SourceError(f"input is not valid JSON: {e}") from e
    if isinstance(data, dict):
        for key in ("issues", "nodes"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data]
    if not isinstance(data, list) or not all(isinstance(d, dict) for d in data):
        raise SourceError("expected an issue object or a list of issue objects")
    return data


def _name(value: object) -> str | None:
    if isinstance(value, dict):
        value = value.get("name")
    return value if isinstance(value, str) and value else None


def normalize(raw: dict) -> Snapshot:
    identifier = next(
        (v for k in ("identifier", "id") if isinstance(v := raw.get(k), str) and ISSUE_RE.match(v)),
        None,
    )
    if identifier is None:
        raise SourceError(
            "issue has no 'identifier' such as ENG-123 "
            f"(fields present: {', '.join(sorted(raw)) or 'none'})"
        )
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        raise SourceError(f"{identifier}: issue has no title")
    description = raw.get("description") or ""
    if not isinstance(description, str):
        raise SourceError(f"{identifier}: description must be text")

    labels = raw.get("labels") or []
    if isinstance(labels, dict):
        labels = labels.get("nodes") or []
    updated = raw.get("updatedAt", raw.get("updated_at"))
    url = raw.get("url")
    return Snapshot(
        identifier=identifier,
        title=title.strip(),
        description=description,
        state=_name(raw.get("state", raw.get("status"))),
        labels=[n for label in labels if (n := _name(label))],
        url=url if isinstance(url, str) else None,
        updated_at=updated if isinstance(updated, str) else None,
        fetched_at=datetime.now(UTC).isoformat(timespec="seconds"),
        hash=content_hash(title, description),
    )


def directory(cfg: Config) -> Path:
    return cfg.sources_dir / TRACKER


def _read(path: Path) -> Snapshot | None:
    if not path.is_file():
        return None
    return Snapshot(**json.loads(path.read_text(encoding="utf-8")))


def _write(path: Path, snap: Snapshot) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(snap), indent=2) + "\n", encoding="utf-8")


def load(cfg: Config, identifier: str, hash_prefix: str | None = None) -> Snapshot | None:
    """The latest snapshot, or the one whose content hash starts with `hash_prefix`."""
    latest = _read(directory(cfg) / f"{identifier}.json")
    if hash_prefix is None or (latest and latest.hash.startswith(hash_prefix)):
        return latest
    return _read(directory(cfg) / f"{identifier}@{hash_prefix[:SHORT_HASH]}.json")


def save(cfg: Config, snap: Snapshot) -> tuple[str, Snapshot | None]:
    """Store a snapshot. Returns ("new" | "unchanged" | "changed", previous snapshot)."""
    previous = load(cfg, snap.identifier)
    if previous is None:
        outcome = "new"
    elif previous.hash == snap.hash:
        outcome = "unchanged"
    else:
        outcome = "changed"
        _write(directory(cfg) / f"{snap.identifier}@{previous.short_hash}.json", previous)
    _write(directory(cfg) / f"{snap.identifier}.json", snap)
    return outcome, previous


def drift(cfg: Config, identifier: str, recorded_hash: str) -> str:
    """Compare the hash a requirement was written from with the latest snapshot."""
    latest = load(cfg, identifier)
    if latest is None:
        return MISSING
    return CURRENT if latest.hash.startswith(recorded_hash) else CHANGED


def diff(old: Snapshot, new: Snapshot) -> str:
    lines = difflib.unified_diff(
        old.content().splitlines(),
        new.content().splitlines(),
        f"{old.identifier} @ {old.short_hash}",
        f"{new.identifier} @ {new.short_hash}",
        lineterm="",
    )
    return "\n".join(lines)
