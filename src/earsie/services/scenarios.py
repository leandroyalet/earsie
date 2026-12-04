"""Use cases about Gherkin scenarios: checking, tracing, approving, publishing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..core.gherkin import GHERKIN_WARNINGS, FeatureFile, Scenario
from ..core.model import ERROR, OFF, REQUIREMENT_ID_RE, WARNING, Finding
from ..storage import features
from ..storage import requirements as store
from ..storage.config import Config


@dataclass
class ScenarioResult:
    file: str
    line: int
    name: str
    requirements: list[str]
    draft: bool
    findings: list[Finding] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "file": self.file,
            "line": self.line,
            "name": self.name,
            "requirements": self.requirements,
            "draft": self.draft,
            "findings": [f.to_dict() for f in self.findings],
        }


def _configured(cfg: Config, findings: list[Finding]) -> list[Finding]:
    out = []
    for f in findings:
        severity = (
            cfg.rule_severity.get(f.rule, f.severity) if f.rule in GHERKIN_WARNINGS else f.severity
        )
        if severity != OFF:
            out.append(replace(f, severity=severity))
    return out


def requirement_tags(cfg: Config, sc: Scenario) -> list[str]:
    """The scenario's tags that name requirements: derived IDs (@ENG-12.1) and
    IDs with a component prefix (@PLAT-001). Other tags shaped like a key, such
    as a ticket (@ENG-12 or @JIRA-42), are ordinary tags."""
    out = []
    for req_id in sc.requirement_ids:
        m = REQUIREMENT_ID_RE.match(req_id)
        if m and (m.group(3) is not None or m.group(1) in cfg.prefixes):
            out.append(req_id)
    return out


def _sound(ff: FeatureFile, sc: Scenario) -> bool:
    """Approved and free of structural errors, so it can count as acceptance criteria."""
    return (
        not sc.draft
        and not any(f.severity == ERROR for f in sc.findings)
        and not any(f.severity == ERROR for _, f in ff.problems)
    )


def check(
    cfg: Config,
    entries: list[store.Entry],
    wanted: Callable[[Path], bool] = lambda p: True,
) -> tuple[list[ScenarioResult], list[store.FileProblem]]:
    statuses = {e.id: e.meta.get("status") for e in entries}
    results, problems = [], []
    for path, ff in features.load_all(cfg):
        if not wanted(path):
            continue
        problems += [store.FileProblem(path, line, f) for line, f in ff.problems]
        for sc in ff.scenarios:
            found = list(sc.findings)
            ids = requirement_tags(cfg, sc)
            if not ids:
                found.append(
                    Finding(
                        "gherkin-untraced",
                        WARNING,
                        "No requirement ID tag (such as @ENG-12.1); the scenario cannot be traced.",
                    )
                )
            for req_id in ids:
                if req_id not in statuses:
                    found.append(
                        Finding(
                            "gherkin-unknown-requirement",
                            ERROR,
                            f"@{req_id} is not a requirement in this repo.",
                        )
                    )
                elif statuses[req_id] == "deprecated":
                    found.append(
                        Finding(
                            "gherkin-deprecated-requirement",
                            WARNING,
                            f"@{req_id} is deprecated.",
                        )
                    )
            results.append(
                ScenarioResult(
                    str(path.relative_to(cfg.root)),
                    sc.line,
                    sc.name,
                    ids,
                    sc.draft,
                    _configured(cfg, found),
                )
            )
    return results, problems


def covered(cfg: Config) -> set[str]:
    """Requirement IDs covered by at least one approved scenario with no errors."""
    return {i for _, ff in features.load_all(cfg) for sc in ff.scenarios if _sound(ff, sc)
            for i in requirement_tags(cfg, sc)}  # fmt: skip


def by_requirement(cfg: Config) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for path, ff in features.load_all(cfg):
        for sc in ff.scenarios:
            for req_id in requirement_tags(cfg, sc):
                out.setdefault(req_id, []).append(
                    {
                        "name": sc.name,
                        "file": str(path.relative_to(cfg.root)),
                        "line": sc.line,
                        "draft": sc.draft,
                    }
                )
    return out


def published(cfg: Config, requirement_ids: set[str]) -> list[str]:
    """Approved scenarios covering any of these requirements, as published text.

    A file's Background goes once before its scenarios, so they read correctly.
    """
    blocks = []
    for _, ff in features.load_all(cfg):
        chosen = [
            sc
            for sc in ff.scenarios
            if _sound(ff, sc) and set(requirement_tags(cfg, sc)) & requirement_ids
        ]
        if not chosen:
            continue
        if ff.background:
            blocks.append(ff.background_text())
        blocks += [sc.text() for sc in chosen]
    return blocks


@dataclass
class Approval:
    approved: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def approve(cfg: Config, path: Path, names: list[str] | None = None) -> Approval:
    """Remove @draft from scenarios with no errors. Only the user runs this."""
    out = Approval()
    path = path.resolve()
    if not path.is_file() or path.suffix != ".feature":
        out.problems.append(f"{path}: not a .feature file")
        return out
    if cfg.requirements_dir.resolve() not in path.parents:
        out.problems.append(f"{path}: not under {cfg.requirements_dir}")
        return out
    entries = store.load_all(cfg)[0]
    results, problems = check(cfg, entries, lambda p: p.resolve() == path)
    if any(p.finding.severity == ERROR for p in problems):
        out.problems.append("the file has errors; run 'earsie check' on it first")
        return out
    ff = features.load(path)
    wanted = set(names or [])
    unknown = wanted - {sc.name for sc in ff.scenarios}
    out.problems += [f"no scenario named '{n}'" for n in sorted(unknown)]

    lines: set[int] = set()
    refused = False
    for sc, result in zip(ff.scenarios, results, strict=True):
        if wanted and sc.name not in wanted:
            continue
        if any(f.severity == ERROR for f in result.findings):
            out.problems.append(f"'{sc.name}' not approved, it has errors")
            refused = True
            continue
        if not sc.draft:
            continue
        lines.update(sc.tag_lines)
        out.approved.append(sc.name)
    if not wanted and not refused:
        # The whole file is approved: also @draft on Feature and Rule tag lines.
        lines.update(ff.header_tag_lines)
    features.remove_draft_tags(path, lines)

    still = {sc.name for sc in features.load(path).scenarios if sc.draft}
    for name in [n for n in out.approved if n in still]:
        out.approved.remove(name)
        out.problems.append(f"'{name}' inherits @draft from its Feature or Rule line")
    return out
