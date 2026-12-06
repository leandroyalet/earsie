"""Stored tickets.

Tickets from a tracker are snapshots: `<sources_dir>/<provider>/ENG-123.json`.
Local tickets are the original, kept in the requirements repo under
`.earsie/tickets/LOC-3.json`. When a ticket's title or description changes,
the previous version is kept beside it as `ENG-123@<hash>.json`, so the change
can be shown later.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import asdict, replace
from pathlib import Path

from ..core.model import SHORT_HASH, TICKET_KEY_RE, Ticket
from ..core.sections import content_hash
from .config import Config
from .files import write_text_atomic

LOCAL_DIR = Path(".earsie") / "tickets"

CURRENT = "current"
CHANGED = "changed"
MISSING = "snapshot-missing"


class TicketError(Exception):
    """A ticket request that cannot be met. `code` is its error code in JSON
    output: "usage" (a wrong request), "not_found", "data" (a stored file that
    cannot be read) or "refused"."""

    def __init__(self, message: str, code: str = "usage"):
        super().__init__(message)
        self.code = code


def provider_for(cfg: Config, key: str) -> str:
    """Which tracker a ticket key belongs to, from its team part."""
    team = key.split("-", 1)[0]
    if team == cfg.local_key:
        return "local"
    if team in cfg.github_keys:
        return "github"
    return "linear"


def directory(cfg: Config, provider: str) -> Path:
    if provider == "local":
        return cfg.root / LOCAL_DIR
    return cfg.sources_dir / provider


def parse_payload(text: str) -> list[dict]:
    """Accept one ticket object, a list of them, {"issues": [...]} / {"nodes": [...]},
    or {"issue": {...}} as some MCP servers return it."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise TicketError(f"input is not valid JSON: {e}") from e
    if isinstance(data, dict) and set(data) == {"issue"} and isinstance(data["issue"], dict):
        data = data["issue"]
    if isinstance(data, dict):
        for key in ("issues", "nodes"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data]
    if not isinstance(data, list) or not all(isinstance(d, dict) for d in data):
        raise TicketError("expected an issue object or a list of issue objects")
    return data


def _name(value: object) -> str | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("identifier")
    return value if isinstance(value, str) and value else None


def _nodes(value: object) -> list:
    if isinstance(value, dict):
        value = value.get("nodes") or []
    return value if isinstance(value, list) else []


def normalize(raw: dict, provider: str = "linear", whole: bool = False) -> Ticket:
    """A ticket from issue JSON in the shape Linear returns (also accepted by `import`).

    With `whole`, the issue must carry its description (null or empty is fine):
    a summary or a list entry without one must not be stored as the ticket."""
    identifier = next(
        (
            v
            for k in ("identifier", "id")
            if isinstance(v := raw.get(k), str) and TICKET_KEY_RE.match(v)
        ),
        None,
    )
    if identifier is None:
        raise TicketError(
            "issue has no 'identifier' such as ENG-123 "
            f"(fields present: {', '.join(sorted(raw)) or 'none'})"
        )
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        raise TicketError(f"{identifier}: issue has no title")
    if whole and "description" not in raw:
        raise TicketError(
            f"{identifier}: the issue has no 'description' field; import the whole issue "
            "as the tracker gives it, not a summary or a list entry"
        )
    description = raw.get("description") or ""
    if not isinstance(description, str):
        raise TicketError(f"{identifier}: description must be text")

    updated = raw.get("updatedAt", raw.get("updated_at"))
    url = raw.get("url")
    uuid = raw.get("id")
    return Ticket.build(
        identifier,
        title,
        description,
        state=_name(raw.get("state", raw.get("status"))),
        labels=[n for label in _nodes(raw.get("labels")) if (n := _name(label))],
        url=url if isinstance(url, str) else None,
        updated_at=updated if isinstance(updated, str) else None,
        provider=provider,
        external_id=uuid if isinstance(uuid, str) and uuid != identifier else None,
        parent=_name(raw.get("parent")),
        children=[n for child in _nodes(raw.get("children")) if (n := _name(child))],
        project=_name(raw.get("project")),
    )


def _read(path: Path) -> Ticket | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        ticket = Ticket.from_dict(data)
    except (ValueError, TypeError) as e:  # bad JSON, bad UTF-8, or missing fields
        raise TicketError(f"{path} cannot be read ({e}); fix or remove it", "data") from e
    if ticket.provider == "local":
        # A local ticket is the original and may be edited by hand or by a merge:
        # its hash is what its text says now, not what the file recorded.
        ticket.hash = content_hash(ticket.title, ticket.description)
    return ticket


def _write(path: Path, ticket: Ticket) -> None:
    write_text_atomic(path, json.dumps(asdict(ticket), indent=2) + "\n")


def load(cfg: Config, key: str, hash_prefix: str | None = None) -> Ticket | None:
    """The latest version of a ticket, or the one whose content hash starts with `hash_prefix`.
    Only a ticket key (ENG-123) can name a stored ticket: anything else is None."""
    if not TICKET_KEY_RE.match(key) or (hash_prefix and not hash_prefix.isalnum()):
        return None
    folder = directory(cfg, provider_for(cfg, key))
    latest = _read(folder / f"{key}.json")
    if hash_prefix is None or (latest and latest.hash.startswith(hash_prefix)):
        return latest
    return _read(folder / f"{key}@{hash_prefix[:SHORT_HASH]}.json")


def load_all(cfg: Config) -> list[Ticket]:
    out = []
    for provider in ("local", "linear", "github"):
        folder = directory(cfg, provider)
        if folder.is_dir():
            out += [
                t for p in sorted(folder.glob("*.json")) if "@" not in p.name if (t := _read(p))
            ]
    return out


def save(cfg: Config, ticket: Ticket) -> tuple[str, Ticket | None]:
    """Store a ticket. Returns ("new" | "unchanged" | "changed", previous version)."""
    folder = directory(cfg, ticket.provider)
    previous = load(cfg, ticket.identifier)
    if previous is None:
        outcome = "new"
    elif previous.hash == ticket.hash:
        outcome = "unchanged"
        if replace(previous, fetched_at=ticket.fetched_at) == ticket:
            return outcome, previous  # nothing new: the file stays as it is
    else:
        outcome = "changed"
        _write(folder / f"{ticket.identifier}@{previous.short_hash}.json", previous)
    _write(folder / f"{ticket.identifier}.json", ticket)
    return outcome, previous


def drift(cfg: Config, key: str, recorded_hash: str) -> str:
    """Compare the hash a requirement was written from with the latest stored ticket."""
    latest = load(cfg, key)
    if latest is None:
        return MISSING
    return CURRENT if latest.hash.startswith(recorded_hash) else CHANGED


def diff(old: Ticket, new: Ticket) -> str:
    lines = difflib.unified_diff(
        old.content().splitlines(),
        new.content().splitlines(),
        f"{old.identifier} @ {old.short_hash}",
        f"{new.identifier} @ {new.short_hash}",
        lineterm="",
    )
    return "\n".join(lines)
