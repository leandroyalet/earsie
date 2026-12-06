from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..core.ears import Parsed, parse
from ..core.model import ERROR, OFF, SHORT_HASH, WARNING, Finding, approval_hash
from ..core.rules import quality
from ..storage import requirements as store
from ..storage import tickets
from ..storage.config import Config


@dataclass
class Result:
    id: str | None
    file: str | None
    line: int | None
    text: str
    status: str | None
    pattern: str | None
    findings: list[Finding]


@dataclass
class TicketResult:
    id: str
    title: str
    policy: str
    findings: list[Finding]


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)
    problems: list[store.FileProblem] = field(default_factory=list)
    root: Path | None = None
    tickets: list[TicketResult] = field(default_factory=list)
    scenarios: list = field(default_factory=list)  # services.scenarios.ScenarioResult

    def _all(self) -> list[Finding]:
        return (
            [f for r in self.results for f in r.findings]
            + [p.finding for p in self.problems]
            + [f for t in self.tickets for f in t.findings]
            + [f for s in self.scenarios for f in s.findings]
        )

    @property
    def errors(self) -> int:
        return sum(f.severity == ERROR for f in self._all())

    @property
    def warnings(self) -> int:
        return sum(f.severity == WARNING for f in self._all())

    def to_dict(self) -> dict:
        return {
            "valid": self.errors == 0,
            "summary": {
                "checked": len(self.results),
                "errors": self.errors,
                "warnings": self.warnings,
            },
            "requirements": [
                {
                    "id": r.id,
                    "file": r.file,
                    "line": r.line,
                    "text": r.text,
                    "status": r.status,
                    "pattern": r.pattern,
                    "findings": [f.to_dict() for f in r.findings],
                }
                for r in self.results
            ],
            "file_problems": [
                {"file": _rel(p.file, self.root), "line": p.line, **p.finding.to_dict()}
                for p in self.problems
            ],
            "scenarios": [s.to_dict() for s in self.scenarios],
            "tickets": [
                {
                    "id": t.id,
                    "title": t.title,
                    "policy": t.policy,
                    "findings": [f.to_dict() for f in t.findings],
                }
                for t in self.tickets
            ],
        }


def _rel(path: Path, root: Path | None) -> str:
    try:
        return str(path.relative_to(root)) if root else str(path)
    except ValueError:
        return str(path)


def check_sentence(
    text: str, cfg: Config, folder: str | None = None
) -> tuple[Parsed, list[Finding]]:
    """EARS syntax plus quality rules for one sentence, with configured severities
    applied. In a component folder, the subject must be that component's (or the
    product's): EARS has one system name, and each component names its own."""
    subjects = cfg.subjects_for(folder)
    parsed = parse(text, subjects)
    if subjects != cfg.subjects and any(f.rule == "ears-subject" for f in parsed.findings):
        anywhere = parse(text, cfg.subjects)
        if not any(f.rule == "ears-subject" for f in anywhere.findings):
            found = (anywhere.subject or "").lower()
            owner = next(
                (c.folder for c in cfg.components if found in (s.lower() for s in c.subjects)),
                "another component",
            )
            allowed = ", ".join(f"'{s}'" for s in subjects)
            anywhere.findings.append(
                Finding(
                    "ears-subject",
                    ERROR,
                    f"'{anywhere.subject}' is the subject of component {owner}; "
                    f"requirements in {folder} use {allowed}. Move it with 'earsie move' "
                    "or change the subject.",
                )
            )
            parsed = anywhere
    findings = list(parsed.findings)
    if parsed.response is not None:
        for f in quality(parsed, cfg.vague_extra, cfg.vague_ignore):
            severity = cfg.rule_severity.get(f.rule, f.severity)
            if severity != OFF:
                findings.append(replace(f, severity=severity))
    return parsed, findings


def _format_findings(entry: store.Entry, cfg: Config, duplicates: set[str]) -> list[Finding]:
    out: list[Finding] = []

    def error(rule: str, message: str) -> None:
        out.append(Finding(rule, ERROR, message))

    if entry.id in duplicates:
        error("format-duplicate-id", f"ID {entry.id} is used by more than one requirement.")
    if entry.approved_hash and approval_hash(entry.text) != entry.approved_hash[:SHORT_HASH]:
        error(
            "approval-changed",
            f"The sentence changed after it was approved (@ {entry.approved_hash}). Have it "
            f"reviewed and run 'earsie approve {entry.id}', or restore the approved text.",
        )
    elif (
        entry.meta.get("status") == "approved"
        and not entry.approved_hash
        and (severity := cfg.rule_severity.get("approval-unrecorded", WARNING)) != OFF
    ):
        out.append(
            Finding(
                "approval-unrecorded",
                severity,
                "Approved, but the approved text is not recorded (approved by an earlier "
                f"earsie). Have it reviewed and run 'earsie approve {entry.id}' before "
                "publishing it.",
            )
        )

    m = store.ID_RE.match(entry.id)
    base, derived = f"{m.group(1)}-{m.group(2)}", m.group(3) is not None
    source = entry.meta.get("source")
    src = store.SOURCE_RE.match(source) if source is not None else None
    if source is not None and not src:
        error("format-source", "source must look like 'ENG-123 @ 3f9a1c2' (issue ID and hash).")
    if derived:
        if source is None:
            error(
                "format-source",
                f"{entry.id} is derived from an issue; add '- source: {base} @ <hash>'.",
            )
        elif src and src.group(1) != base:
            error("format-source", f"ID {entry.id} does not match its source {src.group(1)}.")
        elif src and (state := tickets.drift(cfg, base, src.group(2))) == tickets.MISSING:
            severity = cfg.rule_severity.get("snapshot-missing", WARNING)
            if severity != OFF:
                out.append(
                    Finding(
                        "snapshot-missing",
                        severity,
                        f"No stored copy of {base}, so a change to it cannot be detected; "
                        f"run 'earsie fetch {base}' (or 'earsie import').",
                    )
                )
        elif src and state == tickets.CHANGED:
            severity = cfg.rule_severity.get("source-changed", WARNING)
            if severity != OFF:
                message = (
                    f"Issue {base} changed after this requirement was written; "
                    f"review it with 'earsie trace {entry.id}'."
                )
                out.append(Finding("source-changed", severity, message))
        if m.group(1) in cfg.prefixes:
            error(
                "format-id",
                f"Issue team key '{m.group(1)}' is also a component prefix; rename the prefix "
                "in earsie.toml so issue-derived and component IDs cannot be confused.",
            )
    else:
        if m.group(1) not in cfg.prefixes:
            declared = ", ".join(sorted(cfg.prefixes)) or "none"
            error(
                "format-id",
                f"Prefix '{m.group(1)}' is not a declared component prefix ({declared}). "
                f"Requirements derived from an issue use '<ISSUE>.<n>'.",
            )
        if source is not None:
            error("format-source", f"{entry.id} has a source; its ID should be '<ISSUE>.<n>'.")

    status = entry.meta.get("status")
    if status not in store.STATUSES:
        found = f"'{status}'" if status else "missing"
        error("format-status", f"status is {found}; use one of: {', '.join(store.STATUSES)}.")

    rel = entry.file.relative_to(cfg.requirements_dir).parts
    if len(rel) < 2 or cfg.component(rel[0]) is None:
        declared = ", ".join(c.folder for c in cfg.components) or "none"
        error(
            "format-component",
            f"File is not inside a declared component folder under requirements/ ({declared}).",
        )

    if not entry.text:
        error("format-sentence", "No requirement sentence under the ID heading.")
    return out


def check_repo(cfg: Config, paths: Iterable[Path] = ()) -> Report:
    entries, problems = store.load_all(cfg)
    selected = [p.resolve() for p in paths]

    def wanted(file: Path) -> bool:
        f = file.resolve()
        return not selected or any(f == s or s in f.parents for s in selected)

    counts = Counter(e.id for e in entries)
    duplicates = {i for i, n in counts.items() if n > 1}

    report = Report(root=cfg.root, problems=[p for p in problems if wanted(p.file)])
    parsed_by_id: dict[int, Parsed] = {}
    for entry in entries:
        if not wanted(entry.file):
            continue
        findings = _format_findings(entry, cfg, duplicates)
        pattern = None
        if entry.text:
            parsed, sentence_findings = check_sentence(entry.text, cfg, cfg.folder_of(entry.file))
            pattern = parsed.pattern
            findings += sentence_findings
            if entry.meta.get("status") != "deprecated" and parsed.response is not None:
                parsed_by_id[len(report.results)] = parsed
        report.results.append(
            Result(
                id=entry.id,
                file=_rel(entry.file, cfg.root),
                line=entry.line,
                text=entry.text,
                status=entry.meta.get("status"),
                pattern=pattern,
                findings=findings,
            )
        )
    _file_limits(cfg, report.results, parsed_by_id)
    _duplicates(cfg, entries, report.results)
    from . import scenarios

    report.scenarios, feature_problems = scenarios.check(cfg, entries, wanted)
    report.problems += feature_problems
    if not selected:
        report.tickets = ticket_results(cfg, entries)
    return report


def _same_text(text: str) -> str:
    """A sentence compared for sameness: case, spacing and the final period aside."""
    return " ".join(text.lower().rstrip().rstrip(".").split())


def _duplicates(cfg: Config, entries: list[store.Entry], results: list[Result]) -> None:
    """The same sentence in two live requirements: the later one is reported."""
    severity = cfg.rule_severity.get("duplicate-requirement", WARNING)
    if severity == OFF:
        return

    def order(e: store.Entry) -> tuple:
        m = store.ID_RE.match(e.id)
        return (m.group(1), int(m.group(2)), int(m.group(3) or 0)) if m else (e.id, 0, 0)

    first: dict[str, store.Entry] = {}
    for e in sorted(entries, key=order):
        if e.text and e.meta.get("status") != "deprecated":
            first.setdefault(_same_text(e.text), e)
    for r in results:
        if not r.text or r.status == "deprecated":
            continue
        original = first.get(_same_text(r.text))
        if original is not None and (original.id, _rel(original.file, cfg.root)) != (r.id, r.file):
            where = f"{_rel(original.file, cfg.root)}:{original.line}"
            r.findings.append(
                Finding(
                    "duplicate-requirement",
                    severity,
                    f"The same sentence as {original.id} ({where}); deprecate one of them.",
                )
            )


# A response that moves the system into another state or mode.
_STATE_CHANGE = re.compile(
    r"\b(?:enter|transition (?:to|into)|switch to|change to|go to|move to|return to)\b"
    r".*\b(?:state|mode)\b",
    re.I,
)
SET_SIZE = 3  # how many related requirements before a table or diagram reads better


def _file_limits(cfg: Config, results: list[Result], parsed: dict[int, Parsed]) -> None:
    """Rules over the requirements of one file, where EARS is not the best notation:
    several requirements with the same trigger and different conditions (a decision
    table) and several changes of state (a state-transition diagram). The finding
    goes on the first requirement of the group, once."""
    tables: dict[tuple, list[int]] = defaultdict(list)
    states: dict[str | None, list[int]] = defaultdict(list)
    for i, p in parsed.items():
        clauses = dict(p.clauses)
        if "when" in clauses and len(clauses) > 1:
            key = (
                results[i].file,
                (p.subject or "").lower(),
                " ".join(clauses["when"].lower().split()),
            )
            tables[key].append(i)
        if _STATE_CHANGE.search(p.response or ""):
            states[results[i].file].append(i)

    def add(rule: str, group: list[int], message: str) -> None:
        severity = cfg.rule_severity.get(rule, WARNING)
        if severity != OFF:
            results[group[0]].findings.append(Finding(rule, severity, message, "low"))

    for (_, _, trigger), group in tables.items():
        if len(group) >= SET_SIZE:
            ids = ", ".join(results[i].id or "?" for i in group)
            add(
                "decision-table",
                group,
                f"{len(group)} requirements ({ids}) share the trigger '{trigger}' and differ "
                "by their conditions; a decision table in the notes may state them more clearly.",
            )
    for group in states.values():
        if len(group) >= SET_SIZE:
            ids = ", ".join(results[i].id or "?" for i in group)
            add(
                "state-machine",
                group,
                f"{len(group)} requirements ({ids}) describe changes of state; a state-transition "
                "diagram or table in the notes may be clearer.",
            )


def ticket_results(cfg: Config, entries: list[store.Entry]) -> list[TicketResult]:
    """Policy findings for every stored ticket."""
    from .tickets import coverage, covered_ids

    covered = covered_ids(cfg)
    out = []
    for t in tickets.load_all(cfg):
        c = coverage(cfg, t, entries, covered)
        out.append(TicketResult(t.identifier, t.title, c.policy.name, c.findings))
    return out


def check_ids(cfg: Config, ids: Iterable[str]) -> Report:
    """Check what some IDs name: a requirement ID names that requirement; a
    ticket key names the requirements derived from it and the ticket's policy.
    The scenarios tagged with those requirements are checked too, and the file
    problems of the files that hold them."""
    from .requirements import NotFoundError

    entries = store.load_all(cfg)[0]
    chosen: set[str] = set()
    keys: set[str] = set()
    for ident in ids:
        hits = [e for e in entries if e.id == ident]
        if not hits:
            hits = [e for e in entries if e.source and e.source[0] == ident]
            if not hits and tickets.load(cfg, ident) is None:
                raise NotFoundError(f"'{ident}' is neither a requirement ID nor a stored ticket")
            keys.add(ident)
        chosen |= {e.id for e in hits}

    full = check_repo(cfg)
    report = Report(root=cfg.root)
    report.results = [r for r in full.results if r.id in chosen]
    report.scenarios = [s for s in full.scenarios if chosen & set(s.requirements)]
    files = {r.file for r in report.results} | {s.file for s in report.scenarios}
    report.problems = [p for p in full.problems if _rel(p.file, cfg.root) in files]
    report.tickets = [t for t in full.tickets if t.id in keys]
    return report
