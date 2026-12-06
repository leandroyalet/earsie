"""Use cases about requirements: tracing, listing, status changes and export."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core import sections
from ..core.ears import parse
from ..core.model import ERROR, SHORT_HASH, Finding, Ticket, approval_hash
from ..storage import requirements as store
from ..storage import tickets
from ..storage.config import Config
from .check import check_repo, check_sentence


class NotFoundError(Exception):
    pass


def link(cfg: Config, entry: store.Entry) -> dict:
    """A requirement with the state of its source ticket."""
    row = {
        "id": entry.id,
        "status": entry.meta.get("status"),
        "file": str(entry.file.relative_to(cfg.root)),
        "line": entry.line,
        "text": entry.text,
        "source": None,
        "source_state": None,
        "diff": None,
    }
    if entry.source:
        key, recorded = entry.source
        row["source"] = key
        row["source_state"] = state = tickets.drift(cfg, key, recorded)
        if state == tickets.CHANGED:
            old = tickets.load(cfg, key, recorded)
            if old:
                row["diff"] = tickets.diff(old, tickets.load(cfg, key))
    return row


def derived_from(cfg: Config, key: str, entries: list[store.Entry] | None = None) -> list:
    entries = store.load_all(cfg)[0] if entries is None else entries
    return [e for e in entries if e.source and e.source[0] == key]


@dataclass
class Trace:
    key: str | None
    ticket: Ticket | None
    links: list[dict]
    marked: list[str] = field(default_factory=list)


def trace(cfg: Config, ident: str, reviewed: bool = False) -> Trace:
    ident = ident.strip().upper()  # eng-12.1 is ENG-12.1
    entries = store.load_all(cfg)[0]
    selected = [e for e in entries if e.id == ident]
    if selected:
        key = selected[0].source[0] if selected[0].source else None
    else:
        key = ident
        selected = derived_from(cfg, ident, entries)
        if not selected and tickets.load(cfg, ident) is None:
            raise NotFoundError(f"'{ident}' is neither a requirement ID nor a stored ticket")
    ticket = tickets.load(cfg, key) if key else None

    marked = []
    if reviewed and ticket:
        for e in selected:
            if e.source and tickets.drift(cfg, *e.source) == tickets.CHANGED:
                store.set_meta(e, "source", f"{ticket.identifier} @ {ticket.short_hash}")
                marked.append(e.id)
    from .scenarios import by_requirement

    scenarios = by_requirement(cfg)
    links = [link(cfg, e) | {"scenarios": scenarios.get(e.id, [])} for e in selected]
    return Trace(key, ticket, links, marked)


VIEWS = ("component", "feature", "pattern", "status", "source")


def grouped(
    cfg: Config, by: str, status: str | None = None, component: str | None = None
) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for entry in store.load_all(cfg)[0]:
        parts = entry.file.relative_to(cfg.requirements_dir).with_suffix("").parts
        row = link(cfg, entry) | {
            "component": parts[0] if len(parts) > 1 else None,
            "feature": "/".join(parts),
            "pattern": parse(entry.text, cfg.subjects).pattern if entry.text else None,
        }
        del row["diff"]
        if status and row["status"] != status:
            continue
        if component and row["component"] != component:
            continue
        groups.setdefault(str(row[by] or f"(no {by})"), []).append(row)
    return dict(sorted(groups.items()))


@dataclass
class StatusChange:
    id: str
    before: str | None = None
    problem: str | None = None
    errors: list[Finding] = field(default_factory=list)


def set_status(cfg: Config, ids: list[str], status: str) -> list[StatusChange]:
    out = []
    for req_id in (i.strip().upper() for i in ids):
        matches = [e for e in store.load_all(cfg)[0] if e.id == req_id]
        if len(matches) != 1:
            problem = "not found" if not matches else "used by more than one requirement"
            out.append(StatusChange(req_id, problem=problem))
            continue
        entry = matches[0]
        if status == "approved":
            result = next(r for r in check_repo(cfg, [entry.file]).results if r.line == entry.line)
            errors = [
                f
                for f in result.findings
                if f.severity == ERROR and f.rule not in ("format-status", "approval-changed")
            ]
            if errors:
                out.append(
                    StatusChange(req_id, problem="not approved, it has errors:", errors=errors)
                )
                continue
        before = entry.meta.get("status")
        if status == "approved":
            store.set_meta(entry, "status", f"approved @ {approval_hash(entry.text)}")
            entry.meta["status"] = "approved"
        else:
            store.set_meta(entry, "status", status)
        out.append(StatusChange(req_id, before=before))
    return out


@dataclass
class Edit:
    id: str
    file: str
    before: str
    text: str
    pattern: str | None
    findings: list[Finding]
    status_before: str | None
    status: str | None
    written: bool = False
    problem: str | None = None


def edit(cfg: Config, req_id: str, text: str) -> Edit:
    """Replace a requirement's sentence with `text`, as given.

    Nothing is written if the sentence has errors, or for a deprecated
    requirement. An approved requirement goes back to draft: the change needs
    approving again. The ID, the source and the notes are kept.
    """
    text = " ".join(text.split())
    req_id = req_id.strip().upper()
    matches = [e for e in store.load_all(cfg)[0] if e.id == req_id]
    if not matches:
        raise NotFoundError(f"no requirement {req_id}")
    entry = matches[0]
    status = entry.meta.get("status")
    parsed, findings = check_sentence(text, cfg, cfg.folder_of(entry.file))
    out = Edit(
        req_id,
        str(entry.file.relative_to(cfg.root)),
        entry.text,
        text,
        parsed.pattern,
        findings,
        status,
        status,
    )
    if len(matches) > 1:
        out.problem = "the ID is used by more than one requirement; fix that first"
    elif status == "deprecated":
        out.problem = "it is deprecated; write a new requirement instead"
    elif any(f.severity == ERROR for f in findings):
        out.problem = "not written: the sentence has errors"
    elif text != entry.text:
        store.replace_text(entry, text)
        if status == "approved":
            fresh = next(e for e in store.parse_file(entry.file)[0] if e.id == req_id)
            store.set_meta(fresh, "status", "draft")
            out.status = "draft"
        out.written = True
    return out


@dataclass
class Export:
    key: str
    approved: list[store.Entry]
    drafts: int
    stale: list[str]
    changed: list[str]  # approved, but the sentence changed since: not exported
    unrecorded: list[str]  # approved with no recorded text, and such scenarios: not published
    sections: list[str]
    ticket: Ticket | None

    @property
    def section(self) -> str:
        return "\n".join(self.sections)

    def description(self) -> str | None:
        if self.ticket is None:
            return None
        return sections.with_sections(self.ticket.description, self.sections)


def _suffix(entry: store.Entry) -> int:
    return int(store.ID_RE.match(entry.id).group(3) or 0)


def export(cfg: Config, key: str) -> Export:
    """The managed sections for a ticket: its approved requirements."""
    derived = derived_from(cfg, key)
    approved = sorted((e for e in derived if e.meta.get("status") == "approved"), key=_suffix)
    changed = [e.id for e in approved if approval_changed(e)]
    approved = [e for e in approved if e.id not in changed]
    drafts = sum(e.meta.get("status") == "draft" for e in derived)
    parts = [sections.render_requirements([e.text for e in approved])] if approved else []
    ticket = tickets.load(cfg, key)
    if approved and _gherkin_wanted(cfg, ticket):
        from .scenarios import published

        blocks = published(cfg, {e.id for e in approved})
        if blocks:
            parts.append(sections.render_scenarios(blocks))
    stale = [e.id for e in approved if tickets.drift(cfg, *e.source) == tickets.CHANGED]
    unrecorded = [e.id for e in approved if not e.approved_hash]
    if approved and _gherkin_wanted(cfg, ticket):
        from . import scenarios

        ids = {e.id for e in approved}
        changed += scenarios.changed(cfg, ids)  # left out above; publishing waits for them
        if len(parts) > 1:
            unrecorded += scenarios.unrecorded(cfg, ids)
    return Export(key, approved, drafts, stale, changed, unrecorded, parts, ticket)


def approve_target(item: str) -> str:
    """What to give `earsie approve` for an item of Export.changed or .unrecorded:
    'ENG-1.1' -> ENG-1.1; "'Name' in requirements/x.feature" -> the file."""
    return item.rsplit(" in ", 1)[1] if " in " in item else item


def approval_changed(entry: store.Entry) -> bool:
    """Approved, but the sentence is no longer the one that was approved."""
    recorded = entry.approved_hash
    return bool(recorded) and approval_hash(entry.text) != recorded[:SHORT_HASH]


def _gherkin_wanted(cfg: Config, ticket: Ticket | None) -> bool:
    if ticket is None:
        return True
    from .tickets import policy_for

    return policy_for(cfg, ticket)[0].gherkin != "none"
