"""Use cases about Gherkin scenarios: checking, tracing, adding, changing,
approving, publishing."""

from __future__ import annotations

import re
import textwrap
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..core import gherkin
from ..core.gherkin import DRAFT_TAG, GHERKIN_WARNINGS, HEADER_RE, FeatureFile, Scenario
from ..core.model import ERROR, OFF, REQUIREMENT_ID_RE, WARNING, Finding
from ..storage import features
from ..storage import requirements as store
from ..storage.config import Config


@dataclass
class ScenarioResult:
    file: str | None  # None: not written yet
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


# ---------------------------------------------------------------- adding and changing
#
# Scenarios come in as Gherkin text, written by whoever asks. earsie checks
# them and writes them as given, re-indented and tagged @draft; it never
# changes a step. Feature, Background and Rule lines stay hand-written.

_BLOCKS = ("Feature", "Background", "Rule")


def _headers(lines: list[str]) -> list[tuple[int, str]]:
    """(line, keyword) of each header outside doc strings, counted from 1."""
    out, fence = [], None
    for n, raw in enumerate(lines, 1):
        s = raw.strip()
        if fence:
            fence = None if s.startswith(fence) else fence
        elif s.startswith(('"""', "```")):
            fence = s[:3]
        elif m := HEADER_RE.match(s):
            out.append((n, m.group(1)))
    return out


@dataclass
class Written:
    """The outcome of adding or changing scenarios. Until `written`, line
    numbers refer to the text given; after, to the .feature file."""

    file: str | None = None
    scenarios: list[ScenarioResult] = field(default_factory=list)
    problems: list[tuple[int, Finding]] = field(default_factory=list)
    written: bool = False
    created_file: bool = False
    status_before: str | None = None

    @property
    def valid(self) -> bool:
        found = [f for _, f in self.problems] + [f for s in self.scenarios for f in s.findings]
        return not any(f.severity == ERROR for f in found)

    def problem(self, line: int, rule: str, message: str) -> None:
        self.problems.append((line, Finding(rule, ERROR, message)))


@dataclass
class _Input:
    lines: list[str]
    scenarios: list[Scenario]


def _read(cfg: Config, text: str, entries: list[store.Entry], out: Written) -> _Input:
    """Parse the given scenarios, check them, and tag each one @draft."""
    lines = textwrap.dedent(text.replace("\r\n", "\n")).strip("\n").split("\n")
    for n, keyword in _headers(lines):
        if keyword in _BLOCKS:
            out.problem(
                n,
                "gherkin-structure",
                f"Give scenarios only; write a {keyword} in the .feature file by hand.",
            )
    ff = gherkin.parse("\n".join(["Feature: -", *lines]))  # line n of the text is n + 1
    out.problems += [(line - 1, f) for line, f in ff.problems]
    if not ff.scenarios:
        out.problem(1, "gherkin-empty", "No Scenario in the text.")

    statuses = {e.id: e.meta.get("status") for e in entries}
    names = Counter(sc.name for sc in ff.scenarios)
    for sc in ff.scenarios:
        own = [n - 1 for n in sc.tag_lines if n < sc.line]
        found = _configured(cfg, sc.findings)
        ids = requirement_tags(cfg, sc)
        if not ids:
            found.append(
                Finding(
                    "gherkin-untraced",
                    ERROR,
                    "Tag the scenario with the ID of the requirement it tests, such as @ENG-12.1.",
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
                        ERROR,
                        f"@{req_id} is deprecated; no new scenario can test it.",
                    )
                )
        if names[sc.name] > 1:
            found.append(
                Finding("gherkin-duplicate-name", ERROR, f"Two scenarios are named '{sc.name}'.")
            )
        if own and not sc.draft:
            i = max(own) - 1
            comment = re.search(r"\s#", lines[i])
            at = comment.start() if comment else len(lines[i].rstrip())
            lines[i] = f"{lines[i][:at]} {DRAFT_TAG}{lines[i][at:]}"
        out.scenarios.append(ScenarioResult(None, sc.line - 1, sc.name, ids, True, found))
    return _Input(lines, ff.scenarios)


def _indented(lines: list[str], indent: str) -> list[str]:
    return [indent + line if line.strip() else "" for line in lines]


def _indent_of(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _feature_title(md: Path) -> str:
    if md.is_file():
        for line in store.read_lines(md)[0]:
            line = line.lstrip("﻿")
            if line.startswith("# "):
                return line[2:].strip()
    return md.stem.replace("-", " ").capitalize()


def _file_ready(path: Path, out: Written) -> FeatureFile | None:
    if not path.is_file():
        return None
    ff = features.load(path)
    if any(f.severity == ERROR for _, f in ff.problems):
        out.problem(1, "gherkin-file", f"{out.file} has errors; fix them first (earsie check).")
    return ff


def _rel(cfg: Config, path: Path) -> str:
    try:
        return str(path.relative_to(cfg.root))
    except ValueError:
        return str(path.resolve().relative_to(cfg.root.resolve()))


def _locate(cfg: Config, path: Path, out: Written) -> None:
    """After writing: where each scenario now is in the file."""
    at = {sc.name: sc.line for sc in features.load(path).scenarios}
    for r in out.scenarios:
        r.file, r.line = _rel(cfg, path), at.get(r.name, r.line)


def add(cfg: Config, text: str) -> Written:
    """Add scenarios as drafts to the .feature file beside the requirements
    they test. Nothing is written if anything has an error."""
    entries = store.load_all(cfg)[0]
    out = Written()
    given = _read(cfg, text, entries, out)

    files = {e.id: e.file for e in entries}
    targets = {
        files[i].with_suffix(".feature")
        for r in out.scenarios
        for i in r.requirements
        if i in files
    }
    if len(targets) > 1:
        listed = ", ".join(sorted(_rel(cfg, t) for t in targets))
        out.problem(
            1,
            "gherkin-target",
            f"These scenarios test requirements of several features ({listed}); "
            "add them one feature at a time.",
        )
    if len(targets) != 1:
        return out
    path = targets.pop()
    out.file = _rel(cfg, path)
    indent = "  "
    if (existing := _file_ready(path, out)) is not None:
        taken = {sc.name for sc in existing.scenarios}
        for r in out.scenarios:
            if r.name in taken:
                r.findings.append(
                    Finding(
                        "gherkin-duplicate-name",
                        ERROR,
                        f"{out.file} already has a scenario named '{r.name}'.",
                    )
                )
        if existing.scenarios:
            last = existing.scenarios[-1].line
            indent = _indent_of(store.read_lines(path)[0][last - 1])
    if not out.valid:
        return out
    title = _feature_title(path.with_suffix(".md"))
    out.created_file = features.append_scenarios(path, title, _indented(given.lines, indent))
    out.written = True
    _locate(cfg, path, out)
    return out


def _span(lines: list[str], ff: FeatureFile, i: int) -> tuple[int, int]:
    """First and last line of a scenario: its own tags to its last step,
    table or doc string. Comments and blank lines after it are left out."""
    sc = ff.scenarios[i]
    own = [n for n in sc.tag_lines if n < sc.line]
    start, end = min(own, default=sc.line), len(lines)
    if i + 1 < len(ff.scenarios):
        after = ff.scenarios[i + 1]
        end = min([n for n in after.tag_lines if n < after.line], default=after.line) - 1
    for n, keyword in _headers(lines):
        if sc.line < n <= end and keyword in _BLOCKS:
            end = n - 1
    end = min([end, *(n - 1 for n in ff.header_tag_lines if sc.line < n <= end)])
    while end > sc.line and (not lines[end - 1].strip() or lines[end - 1].lstrip()[:1] == "#"):
        end -= 1
    return start, end


def _same(old: list[str], new: list[str]) -> bool:
    def norm(lines: list[str]) -> list[str]:
        out = []
        for line in lines:
            words = [w for w in line.split() if w != DRAFT_TAG]
            if words:
                out.append(" ".join(words))
        return out

    return norm(old) == norm(new)


def edit(cfg: Config, path: Path, name: str, text: str) -> Written:
    """Put one scenario in place of the scenario named `name`. It becomes a
    draft, to be approved again. Nothing is written if anything has an error."""
    from .requirements import NotFoundError

    path = path.resolve()
    if path.suffix != ".feature" or not path.is_file():
        raise NotFoundError(f"{path} is not a .feature file")
    if cfg.requirements_dir.resolve() not in path.parents:
        raise NotFoundError(f"{path} is not under {cfg.requirements_dir}")
    out = Written(file=_rel(cfg, path))
    ff = _file_ready(path, out)
    matches = [i for i, sc in enumerate(ff.scenarios) if sc.name == name]
    if not matches:
        raise NotFoundError(f"{out.file} has no scenario named '{name}'")
    old = ff.scenarios[matches[0]]
    out.status_before = "draft" if old.draft else "approved"
    if len(matches) > 1:
        out.problem(
            old.line,
            "gherkin-duplicate-name",
            f"{out.file} has several scenarios named '{name}'; rename one first.",
        )

    given = _read(cfg, text, store.load_all(cfg)[0], out)
    if len(given.scenarios) > 1:
        out.problem(1, "gherkin-structure", "Give one scenario to put in its place.")
    others = {sc.name for i, sc in enumerate(ff.scenarios) if i != matches[0]}
    for r in out.scenarios:
        if r.name in others:
            r.findings.append(
                Finding(
                    "gherkin-duplicate-name",
                    ERROR,
                    f"{out.file} already has a scenario named '{r.name}'.",
                )
            )
    if not out.valid:
        return out
    lines = store.read_lines(path)[0]
    start, end = _span(lines, ff, matches[0])
    block = _indented(given.lines, _indent_of(lines[old.line - 1]))
    if not _same(lines[start - 1 : end], block):
        features.replace_lines(path, start, end, block)
        out.written = True
    _locate(cfg, path, out)
    return out
