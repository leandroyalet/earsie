"""Tickets kept in the requirements repo, for work with no tracker.

They live in `.earsie/tickets/<KEY>.json` and are committed with the repo.
"""

from __future__ import annotations

from datetime import UTC, datetime

from ..core.model import TICKET_KEY_RE, Ticket
from ..storage import requirements as store
from ..storage import tickets
from ..storage.config import Config
from .base import CREATE, PARENTS, UPDATE_DESCRIPTION, Conflict, Invalid


class Local:
    name = "local"

    def __init__(self, cfg: Config):
        self.cfg = cfg

    def capabilities(self) -> frozenset[str]:
        return frozenset({PARENTS, CREATE, UPDATE_DESCRIPTION})

    def get(self, key: str) -> Ticket:
        ticket = tickets.load(self.cfg, key)
        if ticket is None or ticket.provider != "local":
            raise Invalid(f"{key}: no local ticket with this key")
        return ticket

    def check_access(self) -> None:
        return None

    def list_projects(self) -> list[dict]:
        return [{"key": self.cfg.local_key, "name": "local tickets", "id": None}]

    def _save(self, ticket: Ticket) -> Ticket:
        ticket.updated_at = datetime.now(UTC).isoformat(timespec="seconds")
        tickets.save(self.cfg, ticket)
        return ticket

    def _rebuilt(self, old: Ticket, **changes) -> Ticket:
        fields = {
            "state": old.state,
            "labels": old.labels,
            "url": None,
            "provider": "local",
            "parent": old.parent,
            "children": old.children,
            "project": old.project,
            "kind": old.kind,
        } | changes
        title = fields.pop("title", old.title)
        description = fields.pop("description", old.description)
        return Ticket.build(old.identifier, title, description, **fields)

    def create(
        self,
        scope: str | None,
        title: str,
        description: str,
        parent: str | None = None,
        labels: list[str] | None = None,
    ) -> Ticket:
        if not title.strip():
            raise Invalid("a ticket needs a title")
        if parent and tickets.provider_for(self.cfg, parent) == "local":
            self.get(parent)  # before anything is written, so a failure leaves nothing behind
        key = self.cfg.local_key
        in_use = [
            int(m.group(2))
            for t in tickets.load_all(self.cfg)
            if (m := TICKET_KEY_RE.match(t.identifier)) and m.group(1) == key
        ]
        number = store.allocate(self.cfg, f"ticket:{key}", in_use)
        ticket = Ticket.build(
            f"{key}-{number}",
            title,
            description,
            state="open",
            labels=list(labels or []),
            provider="local",
        )
        self._save(ticket)
        if parent:
            self.set_parent(ticket.identifier, parent)
            ticket = self.get(ticket.identifier)
        return ticket

    def set_parent(self, key: str, parent: str, replace: bool = False) -> None:
        child = self.get(key)
        if parent == key:
            raise Invalid(f"{key} cannot be its own parent")
        new_parent = self.get(parent) if tickets.provider_for(self.cfg, parent) == "local" else None
        ancestor, seen = new_parent, set()
        while ancestor is not None and ancestor.identifier not in seen:
            if ancestor.identifier == key:
                raise Invalid(f"{parent} is under {key}; {key} cannot be its child")
            seen.add(ancestor.identifier)
            up = ancestor.parent
            ancestor = (
                tickets.load(self.cfg, up)
                if up and tickets.provider_for(self.cfg, up) == "local"
                else None
            )
        if child.parent and child.parent != parent:
            if not replace:
                raise Conflict(f"{key} already has the parent {child.parent}; use --replace")
            if tickets.provider_for(self.cfg, child.parent) == "local":
                old = self.get(child.parent)
                self._save(self._rebuilt(old, children=[c for c in old.children if c != key]))
        self._save(self._rebuilt(child, parent=parent))
        if new_parent and key not in new_parent.children:
            self._save(self._rebuilt(new_parent, children=[*new_parent.children, key]))

    def update_description(self, key: str, description: str) -> Ticket:
        return self._save(self._rebuilt(self.get(key), description=description))

    def edit(
        self,
        key: str,
        title: str | None = None,
        description: str | None = None,
        labels: list[str] | None = None,
        state: str | None = None,
    ) -> tuple[str, Ticket]:
        old = self.get(key)
        if title is not None and not title.strip():
            raise Invalid("a ticket needs a title")
        if state is not None and not state.strip():
            raise Invalid("a state needs a name, e.g. open or closed")
        given = (("title", title), ("description", description), ("labels", labels),
                 ("state", state.strip() if state else None))  # fmt: skip
        changes = {k: v for k, v in given if v is not None}
        new = self._rebuilt(old, **changes)
        new.updated_at = datetime.now(UTC).isoformat(timespec="seconds")
        outcome, _ = tickets.save(self.cfg, new)
        return outcome, new
