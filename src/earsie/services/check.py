from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..core.ears import Parsed, parse
from ..core.model import ERROR, OFF, WARNING, Finding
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


def check_sentence(text: str, cfg: Config) -> tuple[Parsed, list[Finding]]:
    """EARS syntax plus quality rules for one sentence, with configured severities applied."""
    parsed = parse(text, cfg.subjects)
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
        elif src and tickets.drift(cfg, base, src.group(2)) == tickets.CHANGED:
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
    for entry in entries:
        if not wanted(entry.file):
            continue
        findings = _format_findings(entry, cfg, duplicates)
        pattern = None
        if entry.text:
            parsed, sentence_findings = check_sentence(entry.text, cfg)
            pattern = parsed.pattern
            findings += sentence_findings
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
    from . import scenarios

    report.scenarios, feature_problems = scenarios.check(cfg, entries, wanted)
    report.problems += feature_problems
    if not selected:
        report.tickets = ticket_results(cfg, entries)
    return report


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
