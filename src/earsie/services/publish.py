"""Publishing approved requirements and scenarios to a ticket, safely.

Only the managed sections are written; everything else in the description is
kept as it is in the tracker. The steps: fetch the ticket, stop if anything
needs review, show the change with its digest, and write only when asked with
that digest, so what is written is exactly what was reviewed. Right before
writing, the ticket is read again in case somebody changed it meanwhile.

When nothing is approved any more but the ticket still shows published
sections, the plan removes them.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from dataclasses import dataclass, field

from .. import providers
from ..core import sections
from ..core.model import Ticket
from ..providers.base import UPDATE_DESCRIPTION, Conflict, Unsupported
from ..storage import tickets
from ..storage.config import Config
from . import requirements as reqs
from . import tickets as ticket_service

GITHUB_BODY_LIMIT = 65536


@dataclass
class Plan:
    key: str
    provider: str
    ticket: Ticket
    description: str
    diff: str
    unchanged: bool
    blocked: list[str] = field(default_factory=list)
    requirements: list[str] = field(default_factory=list)
    scenarios: bool = False
    removal: bool = False  # nothing approved: the published sections go

    @property
    def digest(self) -> str:
        """Names this exact change: the ticket as read, and the description to write."""
        h = hashlib.sha256()
        ticket = self.ticket
        for part in (self.key, ticket.updated_at or "", ticket.description, self.description):
            h.update(part.encode("utf-8") + b"\0")
        return h.hexdigest()[:12]


def _normal(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").strip().split("\n"))


_ITEM = re.compile(r"^\s*(\d+)(\\?)[.)][ \t]+")


def _aligned(text: str) -> str:
    """As _normal, and a numbered item's indentation ignored: Linear right-aligns
    the numbers of a long list (" 1." ... "10."), which is the same list."""
    return "\n".join(_ITEM.sub(r"\1\2. ", line) for line in _normal(text).split("\n"))


def _same_items(text: str) -> str:
    """As _aligned, and "1\\." read as "1.": a tracker that escapes the numbers of
    a published list would otherwise be asked to take it again on every publish."""
    return "\n".join(_ITEM.sub(r"\1. ", line) for line in _normal(text).split("\n"))


def plan(cfg: Config, ref: str, allow_incomplete: bool = False) -> Plan:
    key = ticket_service.resolve_key(cfg, ref)
    name = tickets.provider_for(cfg, key)
    adapter = providers.get(cfg, name)
    if UPDATE_DESCRIPTION not in adapter.capabilities():
        raise Unsupported(f"{name} cannot update ticket descriptions")
    fresh = adapter.get(key)
    ticket_service.store_all(cfg, [fresh])  # flags requirements whose source changed

    ex = reqs.export(cfg, key)
    # Only when nothing is waiting for approval: a draft or a changed requirement
    # is more likely to be approved next than to be withdrawn.
    removal = (
        not ex.approved
        and not ex.drafts
        and not ex.changed
        and bool(sections.managed_text(fresh.description).strip())
    )
    blocked = []
    for item in ex.changed:
        blocked.append(
            f"{item} changed after it was approved; have it reviewed and approved again "
            f"('earsie approve {reqs.approve_target(item)}')"
        )
    for item in ex.unrecorded:
        blocked.append(
            f"{item} was approved by an earlier earsie, which did not record the approved "
            f"text; have it reviewed and run 'earsie approve {reqs.approve_target(item)}'"
        )
    if not ex.approved and not ex.changed and not removal:
        drafts = f" ({ex.drafts} still draft)" if ex.drafts else ""
        blocked.append(f"no approved requirements are derived from {key}{drafts}")
    if ex.stale:
        blocked.append(
            f"{key} changed after {', '.join(ex.stale)} were written; review with "
            f"'earsie trace {key}' and mark them reviewed first"
        )
    cover = ticket_service.coverage(cfg, fresh)
    if not cover.complete and not allow_incomplete and not removal:
        reasons = "; ".join(f.message for f in cover.findings)
        blocked.append(f"{reasons} (use --allow-incomplete to publish anyway)")

    writes = ex.approved or removal
    current = fresh.description.replace("\r\n", "\n")
    new = sections.with_sections(fresh.description, ex.sections) if writes else current
    if name == "github" and len(new) > GITHUB_BODY_LIMIT:
        blocked.append(f"the description would exceed GitHub's {GITHUB_BODY_LIMIT} characters")
    # A blocked plan writes nothing, so it shows no change.
    diff = (
        ""
        if blocked
        else "\n".join(
            difflib.unified_diff(
                current.splitlines(),
                new.splitlines(),
                f"{key} now",
                f"{key} published",
                lineterm="",
            )
        )
    )
    return Plan(
        key,
        name,
        fresh,
        new,
        diff,
        unchanged=bool(writes) and _same_items(new) == _same_items(current),
        blocked=blocked,
        requirements=[e.id for e in ex.approved],
        scenarios=len(ex.sections) > 1,
        removal=removal,
    )


def apply(cfg: Config, p: Plan) -> tuple[Ticket, list[str]]:
    """Write the planned description. Returns the ticket as stored after, and warnings."""
    adapter = providers.get(cfg, p.provider)
    now = adapter.get(p.key)
    if now.hash != p.ticket.hash or now.updated_at != p.ticket.updated_at:
        raise Conflict(f"{p.key} changed while publishing; run 'earsie publish {p.key}' again")
    after = adapter.update_description(p.key, p.description)
    ticket_service.store_all(cfg, [after])

    warnings = []
    if _aligned(sections.managed_text(after.description)) != _aligned(
        sections.managed_text(p.description)
    ):
        warnings.append(
            f"{p.provider} changed the formatting of the published sections on save; "
            "check them in the tracker"
        )
    if after.hash != p.ticket.hash:
        warnings.append(
            f"the rest of the description changed on save; review with 'earsie trace {p.key}'"
        )
    return after, warnings
