from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime

from .sections import content_hash

ERROR = "error"
WARNING = "warning"
OFF = "off"

TICKET_KEY_RE = re.compile(r"^([A-Z][A-Z0-9]*)-(\d+)$")
# PLAT-001 (component prefix) or ENG-123.1 (derived from a ticket)
REQUIREMENT_ID_RE = re.compile(r"^([A-Z][A-Z0-9]*)-(\d+)(?:\.(\d+))?$")
SHORT_HASH = 7


def approval_hash(text: str) -> str:
    """What `- status: approved @ <hash>` records: the sentence that was approved,
    with spacing and line breaks normalised."""
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()[:SHORT_HASH]


@dataclass(frozen=True)
class Finding:
    """One problem found in a requirement, a scenario, a ticket or a file."""

    rule: str
    severity: str
    message: str
    confidence: str = "high"

    def to_dict(self) -> dict[str, str]:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "message": self.message,
            "confidence": self.confidence,
        }


@dataclass
class Ticket:
    """A ticket as earsie knows it, whichever tracker it comes from.

    `identifier` is the key used in requirement IDs (ENG-12, BGH-7, LOC-3).
    `external_id` is the tracker's own reference when it differs from the key
    (a Linear UUID, "owner/repo#7" on GitHub). `parent` and `children` hold keys,
    or "owner/repo#n" for GitHub issues in repos with no key in earsie.toml.
    """

    identifier: str
    title: str
    description: str
    state: str | None
    labels: list[str]
    url: str | None
    updated_at: str | None
    fetched_at: str
    hash: str
    provider: str = "linear"
    external_id: str | None = None
    parent: str | None = None
    children: list[str] = field(default_factory=list)
    project: str | None = None
    kind: str | None = None

    @property
    def short_hash(self) -> str:
        return self.hash[:SHORT_HASH]

    @property
    def team(self) -> str:
        return self.identifier.split("-", 1)[0]

    @property
    def repo(self) -> str | None:
        if self.provider == "github" and self.external_id:
            return self.external_id.split("#", 1)[0]
        return None

    def content(self) -> str:
        return f"{self.title}\n\n{self.description}".rstrip() + "\n"

    @classmethod
    def build(cls, identifier: str, title: str, description: str = "", **extra) -> Ticket:
        """A ticket fetched now, with its content hash computed."""
        return cls(
            identifier=identifier,
            title=title.strip(),
            description=description,
            state=extra.pop("state", None),
            labels=extra.pop("labels", []),
            url=extra.pop("url", None),
            updated_at=extra.pop("updated_at", None),
            fetched_at=datetime.now(UTC).isoformat(timespec="seconds"),
            hash=content_hash(title, description),
            **extra,
        )

    @classmethod
    def from_dict(cls, data: dict) -> Ticket:
        """Read a stored ticket, including files written before the newer fields existed.
        Raises ValueError naming the first field of the wrong type."""
        names = {f.name for f in fields(cls)}
        ticket = cls(**{k: v for k, v in data.items() if k in names})
        for name in _TEXT:
            if not isinstance(getattr(ticket, name), str):
                raise ValueError(f"'{name}' must be text")
        for name in _OPTIONAL_TEXT:
            if not isinstance(getattr(ticket, name), str | None):
                raise ValueError(f"'{name}' must be text or null")
        for name in _TEXT_LISTS:
            value = getattr(ticket, name)
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ValueError(f"'{name}' must be a list of text")
        return ticket


_TEXT = ("identifier", "title", "description", "fetched_at", "hash", "provider")
_OPTIONAL_TEXT = ("state", "url", "updated_at", "external_id", "parent", "project", "kind")
_TEXT_LISTS = ("labels", "children")
