"""Use cases of the quality engine: assessing requirements and comparing an
original with what it was rewritten into.

This is the one place where general quality (core/quality.py) and EARS
compliance (services/check.py) meet: each is computed on its own and they are
reported side by side, never mixed into one score.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core import compare as compare_core
from ..core import quality, sections
from ..core.model import OFF, approval_hash
from ..storage import requirements as store
from ..storage import tickets
from ..storage.config import Config
from .check import check_sentence
from .requirements import NotFoundError

# Rules `check` reports that belong to EARS, not to general quality: they are
# about where clauses go or what EARS states poorly. Shown under "ears".
EARS_ONLY = (
    "misplaced-clause",
    "negative-ubiquitous",
    "multiple-triggers",
    "formula",
    "constraint",
)


def disabled(cfg: Config) -> list[str]:
    """Quality rules not run: [quality] disable, and shared rule IDs set "off" under [rules]."""
    off = {r for r in quality.RULES if cfg.rule_severity.get(r) == OFF}
    return sorted(off | set(cfg.quality_disabled))


def scoring_of(cfg: Config) -> dict:
    return quality.scoring(cfg.quality_weights, cfg.quality_pass_score, disabled(cfg))


def _assess(cfg: Config, text: str, related=()) -> quality.Assessment:
    return quality.assess(
        text,
        vague_extra=cfg.vague_extra,
        vague_ignore=cfg.vague_ignore,
        disabled=disabled(cfg),
        weights=cfg.quality_weights,
        pass_score=cfg.quality_pass_score,
        related=related,
    )


def ears_of(cfg: Config, text: str, folder: str | None = None) -> dict:
    """EARS compliance, as `check` sees it: syntax errors and the EARS-only rules."""
    if not text.strip():
        return {"compliant": None, "pattern": None, "findings": []}
    parsed, findings = check_sentence(text, cfg, folder)
    mine = [f for f in findings if f.rule.startswith("ears-") or f.rule in EARS_ONLY]
    return {
        "compliant": not any(f.rule.startswith("ears-") for f in mine),
        "pattern": parsed.pattern,
        "findings": [f.to_dict() for f in mine],
    }


@dataclass
class Assessed:
    id: str | None
    file: str | None
    line: int | None
    assessment: quality.Assessment
    ears: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.assessment.text

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "file": self.file,
            "line": self.line,
            "text": self.text,
            **self.assessment.to_dict(),
            "ears": self.ears,
        }


def summary(rows: list[Assessed]) -> dict:
    statuses = [r.assessment.status for r in rows]
    return {
        "assessed": len(rows),
        "pass": statuses.count(quality.PASS),
        "fail": statuses.count(quality.FAIL),
        "not_assessed": statuses.count(quality.NOT_ASSESSED),
        "critical": sum(len(r.assessment.critical) for r in rows),
    }


def assess_text(cfg: Config, text: str, related=()) -> Assessed:
    return Assessed(None, None, None, _assess(cfg, text, related), ears_of(cfg, text))


def _live(e: store.Entry) -> bool:
    return e.meta.get("status") != "deprecated"


def related_entries(entry: store.Entry, entries: list[store.Entry]) -> list[store.Entry]:
    """The live requirements a requirement belongs with: those derived from the
    same ticket, or, for a component requirement, those in the same feature file."""
    if entry.source:
        same = [e for e in entries if e.source and e.source[0] == entry.source[0]]
    else:
        same = [e for e in entries if e.file == entry.file and not e.source]
    return [e for e in same if e is not entry and _live(e) and e.text]


def assess_entry(cfg: Config, entry: store.Entry, entries: list[store.Entry]) -> Assessed:
    related = [(e.id, e.text) for e in related_entries(entry, entries)]
    return Assessed(
        entry.id,
        str(entry.file.relative_to(cfg.root)),
        entry.line,
        _assess(cfg, entry.text, related),
        ears_of(cfg, entry.text, cfg.folder_of(entry.file)),
    )


def select(cfg: Config, ids, entries: list[store.Entry]) -> list[store.Entry]:
    """What IDs name, in storage order: a requirement ID that requirement, a
    ticket key the live requirements derived from it. No IDs: every live one."""
    ids = [i.strip().upper() for i in ids]
    if not ids:
        return [e for e in entries if _live(e)]
    chosen: set[int] = set()
    for ident in ids:
        if not store.ID_RE.match(ident):
            raise NotFoundError(f"'{ident}' is neither a requirement ID nor a ticket key")
        hits = [n for n, e in enumerate(entries) if e.id == ident]
        if not hits:
            hits = [n for n, e in enumerate(entries) if e.source and e.source[0] == ident]
            hits = [n for n in hits if _live(entries[n])]
            if not hits and tickets.load(cfg, ident) is None:
                raise NotFoundError(f"'{ident}' is neither a requirement ID nor a stored ticket")
        chosen.update(hits)
    return [e for n, e in enumerate(entries) if n in chosen]


def assess_ids(cfg: Config, ids) -> list[Assessed]:
    entries = store.load_all(cfg)[0]
    return [assess_entry(cfg, e, entries) for e in select(cfg, ids, entries)]


# ---------------------------------------------------------------- compare


def _original(text: str) -> str:
    return compare_core.prose(text) if "\n" in text.strip() else " ".join(text.split())


def compare(
    cfg: Config,
    ticket: str | None = None,
    original: str | None = None,
    to_ids=(),
    to_texts=(),
) -> dict:
    """Compare an original (a stored ticket's description, or text) with the
    requirements it was rewritten into: those derived from the ticket, or the
    ones named. Raises NotFoundError when there is nothing to compare."""
    entries = store.load_all(cfg)[0]
    if ticket is not None:
        key = ticket.strip().upper()
        t = tickets.load(cfg, key)
        if t is None:
            raise NotFoundError(f"no stored ticket {key}; fetch or import it first")
        text = _original(sections.strip_sections(t.description)) or t.title
        source = {"kind": "ticket", "id": key, "hash": t.short_hash}
    else:
        key, text = None, _original(original or "")
        source = {"kind": "text", "id": None, "hash": approval_hash(text)}

    chosen: list[tuple[str, str, str | None, store.Entry | None, str]] = []
    warnings: list[str] = []
    for ident in to_ids:
        ident = ident.strip().upper()
        hits = [e for e in entries if e.id == ident]
        if not hits:
            raise NotFoundError(f"no requirement {ident}")
        if not _live(hits[0]):
            warnings.append(f"{ident} is deprecated; it is compared because --to names it")
        chosen.append((ident, "explicit", _state(cfg, hits[0]), hits[0], hits[0].text))
    for n, t_text in enumerate(to_texts, 1):
        chosen.append((f"#{n}", "text", None, None, " ".join(t_text.split())))
    if not chosen:
        if key is None:
            raise ValueError("name the rewritten requirements with --to or --to-text")
        for e in entries:
            if e.source and e.source[0] == key:
                if _live(e):
                    chosen.append((e.id, "source", _state(cfg, e), e, e.text))
                else:
                    warnings.append(f"{e.id} is deprecated and left out; name it with --to "
                                    "to compare it")  # fmt: skip
        if not chosen:
            raise NotFoundError(f"no requirements are derived from {key}; name them with --to")

    members: list[Assessed] = []
    for label, _, _, entry, member_text in chosen:
        related = [(other, t) for other, _, _, _, t in chosen if other != label]
        folder = cfg.folder_of(entry.file) if entry else None
        members.append(
            Assessed(
                label,
                str(entry.file.relative_to(cfg.root)) if entry else None,
                entry.line if entry else None,
                _assess(cfg, member_text, related),
                ears_of(cfg, member_text, folder),
            )
        )
    before = Assessed(key, None, None, _assess(cfg, text), ears_of(cfg, text))
    report = compare_core.compare(
        before.assessment,
        [(m.id, m.assessment) for m in members],
        cfg.quality_weights,
        cfg.quality_pass_score,
    )
    return {
        "scoring": scoring_of(cfg),
        "relationship": {
            "type": "one-to-one" if len(members) == 1 else "one-to-many",
            "original": source,
            "transformed": [
                {
                    "id": label,
                    "link": link,
                    "status": entry.meta.get("status") if entry else None,
                    "source_state": state,
                }
                for label, link, state, entry, _ in chosen
            ],
        },
        "warnings": warnings,
        "before": before.to_dict(),
        "after": {**report["after"], "requirements": [m.to_dict() for m in members]},
        "compared_dimensions": report["compared_dimensions"],
        "excluded_dimensions": report["excluded_dimensions"],
        "score": report["score"],
        "dimensions": report["dimensions"],
        "issues": report["issues"],
        "ears": {
            "before": {"compliant": before.ears["compliant"]},
            "after": {
                "compliant": all(m.ears["compliant"] is True for m in members),
                "compliant_count": sum(m.ears["compliant"] is True for m in members),
                "total": len(members),
            },
        },
        "structural": report["structural"],
        "semantic_equivalence": report["semantic_equivalence"],
        "verdict": report["verdict"],
    }


def _state(cfg: Config, entry: store.Entry) -> str | None:
    return tickets.drift(cfg, *entry.source) if entry.source else None
