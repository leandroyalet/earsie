"""Use cases about tickets: storing, fetching, and the requirements they lead to."""

from __future__ import annotations

from dataclasses import dataclass

from .. import providers
from ..core.model import TICKET_KEY_RE, Ticket
from ..storage import requirements as store
from ..storage import tickets
from ..storage.config import Config


@dataclass
class Stored:
    ticket: Ticket
    outcome: str  # new | unchanged | changed
    stale: list[str]  # requirements written from an earlier version
    diff: str | None


def resolve_key(cfg: Config, ref: str) -> str:
    """A ticket key from what a user typed: ENG-12, eng-12, or owner/repo#7."""
    ref = ref.strip()
    if "#" in ref:
        repo, _, number = ref.partition("#")
        key = cfg.github_key(repo)
        if key is None:
            raise tickets.TicketError(
                f"repo '{repo}' has no key in earsie.toml; add it under "
                '[[providers.github.repos]] with a short key, e.g. key = "BGH"'
            )
        if not number.isdigit():
            raise tickets.TicketError(f"'{ref}' is not an issue reference such as owner/repo#7")
        return f"{key}-{number}"
    key = ref.upper()
    if not TICKET_KEY_RE.match(key):
        raise tickets.TicketError(f"'{ref}' is not a ticket key such as ENG-123")
    return key


def check_keys(cfg: Config, items: list[Ticket]) -> None:
    for t in items:
        if t.team in cfg.prefixes:
            raise tickets.TicketError(
                f"{t.identifier}: team key '{t.team}' is also a component prefix in earsie.toml; "
                "rename the prefix so the two kinds of ID cannot be confused"
            )


def store_all(cfg: Config, items: list[Ticket]) -> list[Stored]:
    """Store tickets and report requirements whose source changed. Edits no requirement."""
    check_keys(cfg, items)
    entries = store.load_all(cfg)[0]
    out = []
    for t in items:
        outcome, previous = tickets.save(cfg, t)
        stale = [
            e.id
            for e in entries
            if e.source and e.source[0] == t.identifier and not t.hash.startswith(e.source[1])
        ]
        diff = tickets.diff(previous, t) if stale and outcome == "changed" else None
        out.append(Stored(t, outcome, stale, diff))
    return out


def fetch(cfg: Config, refs: list[str], children: bool = False, limit: int = 100) -> list[Stored]:
    """Read tickets from their trackers and store them. With `children`, follow sub-tickets."""
    queue = [resolve_key(cfg, r) for r in refs]
    seen: set[str] = set()
    fetched: list[Ticket] = []
    adapters: dict[str, providers.Provider] = {}
    while queue and len(fetched) < limit:
        key = queue.pop(0)
        if key in seen:
            continue
        seen.add(key)
        name = tickets.provider_for(cfg, key)
        if name not in adapters:
            adapters[name] = providers.get(cfg, name)
        ticket = adapters[name].get(key)
        fetched.append(ticket)
        if children:
            queue += [c for c in ticket.children if TICKET_KEY_RE.match(c)]
    return store_all(cfg, fetched)
