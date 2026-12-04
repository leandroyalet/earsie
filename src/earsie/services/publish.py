"""Publishing approved requirements and scenarios to a ticket, safely.

Only the managed sections are written; everything else in the description is
kept as it is in the tracker. The steps: fetch the ticket, stop if anything
needs review, show the change, and write only when asked, after checking
that nobody changed the ticket in the meantime.
"""

from __future__ import annotations

import difflib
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


def _normal(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").strip().split("\n"))


def plan(cfg: Config, ref: str, allow_incomplete: bool = False) -> Plan:
    key = ticket_service.resolve_key(cfg, ref)
    name = tickets.provider_for(cfg, key)
    adapter = providers.get(cfg, name)
    if UPDATE_DESCRIPTION not in adapter.capabilities():
        raise Unsupported(f"{name} cannot update ticket descriptions")
    fresh = adapter.get(key)
    ticket_service.store_all(cfg, [fresh])  # flags requirements whose source changed

    ex = reqs.export(cfg, key)
    blocked = []
    if not ex.approved:
        drafts = f" ({ex.drafts} still draft)" if ex.drafts else ""
        blocked.append(f"no approved requirements are derived from {key}{drafts}")
    if ex.stale:
        blocked.append(
            f"{key} changed after {', '.join(ex.stale)} were written; review with "
            f"'earsie trace {key}' and mark them reviewed first"
        )
    cover = ticket_service.coverage(cfg, fresh)
    if not cover.complete and not allow_incomplete:
        reasons = "; ".join(f.message for f in cover.findings)
        blocked.append(f"{reasons} (use --allow-incomplete to publish anyway)")

    new = sections.with_sections(fresh.description, ex.sections) if ex.approved else ""
    if name == "github" and len(new) > GITHUB_BODY_LIMIT:
        blocked.append(f"the description would exceed GitHub's {GITHUB_BODY_LIMIT} characters")
    current = fresh.description.replace("\r\n", "\n")
    diff = "\n".join(
        difflib.unified_diff(
            current.splitlines(), new.splitlines(), f"{key} now", f"{key} published", lineterm=""
        )
    )
    return Plan(
        key,
        name,
        fresh,
        new,
        diff,
        unchanged=bool(ex.approved) and _normal(new) == _normal(current),
        blocked=blocked,
        requirements=[e.id for e in ex.approved],
        scenarios=len(ex.sections) > 1,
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
    if _normal(sections.managed_text(after.description)) != _normal(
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
