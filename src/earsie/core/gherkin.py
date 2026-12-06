"""Hand-written reader for the Gherkin subset earsie checks.

Feature, Rule, Background, Scenario (Example), Scenario Outline (Scenario
Template), Examples (Scenarios), Given/When/Then/And/But/*, tags, data tables
and doc strings, in English. Only the structure is checked, never what a
scenario says.

A scenario is linked to requirements by tags that are requirement IDs
(@ENG-12.1). A scenario tagged @draft is not approved yet.
"""

from __future__ import annotations

import hashlib
import re
import textwrap
from dataclasses import dataclass, field

from .model import ERROR, REQUIREMENT_ID_RE, WARNING, Finding

DRAFT_TAG = "@draft"
APPROVED_PREFIX = "@approved-"  # @approved-<hash>: what was approved, written by `approve`
APPROVED_TAG_RE = re.compile(r"(?<!\S)@approved-([0-9a-f]{7,64})(?!\S)")
GHERKIN_WARNINGS = (
    "gherkin-multiple-cycles",
    "gherkin-untraced",
    "gherkin-deprecated-requirement",
    "approval-unrecorded",
)

_HEADER = re.compile(
    r"^(Feature|Rule|Background|Scenario Outline|Scenario Template|Scenario|Example|"
    r"Examples|Scenarios):\s*(.*)$"
)
HEADER_RE = _HEADER
_STEP = re.compile(r"^(Given|When|Then|And|But|\*)(?:\s+(.*))?$")
_LANGUAGE = re.compile(r"^#\s*language\s*:\s*(\S+)", re.I)
_PLACEHOLDER = re.compile(r"<([^<>]+)>")
_PHASE = {"Given": 0, "When": 1, "Then": 2}


@dataclass
class Step:
    keyword: str
    text: str
    line: int


@dataclass
class Scenario:
    name: str
    line: int
    tags: list[str] = field(default_factory=list)
    tag_lines: list[int] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    outline: bool = False
    examples: list[list[str]] = field(default_factory=list)  # header row of each Examples
    examples_lines: list[int] = field(default_factory=list)  # line of each Examples keyword
    step_args: list[str] = field(default_factory=list)  # step tables and doc strings
    lines: list[str] = field(default_factory=list)  # source text, for publishing
    background: str = ""  # the Feature's Background, published before it
    rule_background: str = ""  # its Rule's Background, if any, published before it too
    rule_lines: list[str] = field(default_factory=list, repr=False)
    rule: str = ""  # the name of its Rule, if any
    findings: list[Finding] = field(default_factory=list)

    @property
    def requirement_ids(self) -> list[str]:
        ids = [t[1:] for t in self.tags if REQUIREMENT_ID_RE.match(t[1:])]
        return list(dict.fromkeys(ids))

    @property
    def draft(self) -> bool:
        return DRAFT_TAG in self.tags

    @property
    def approved_hash(self) -> str | None:
        """The hash its @approved-<hash> tag records, if any."""
        found = [m.group(1) for t in self.tags if (m := APPROVED_TAG_RE.fullmatch(t))]
        return found[-1] if found else None

    def approval_hash(self, requirement_ids: list[str]) -> str:
        """What an approval records: the requirements it tests (given by the caller,
        who knows which tags are requirements), the file's Background, which is
        published with it, and its name and steps, with spacing normalised.
        Comments and other tags do not count."""
        rule = f"Rule: {self.rule}" if self.rule else ""
        text = "\n".join([self.background, rule, self.rule_background, self.text()])
        lines = [" ".join(line.split()) for line in text.split("\n")]
        content = "\n".join([" ".join(sorted(requirement_ids)), *filter(None, lines)])
        return hashlib.sha256(content.encode("utf-8")).hexdigest()[:7]

    def approval_changed(self, requirement_ids: list[str]) -> bool:
        recorded = self.approved_hash
        return recorded is not None and recorded[:7] != self.approval_hash(requirement_ids)

    def text(self) -> str:
        """The scenario as published: no tags, no comments."""
        return textwrap.dedent("\n".join(self.lines)).strip("\n")


@dataclass
class FeatureFile:
    name: str | None = None
    scenarios: list[Scenario] = field(default_factory=list)
    background: list[str] = field(default_factory=list)
    problems: list[tuple[int, Finding]] = field(default_factory=list)  # not tied to a scenario
    header_tag_lines: list[int] = field(default_factory=list)  # tags of Feature and Rule

    def background_text(self) -> str:
        return textwrap.dedent("\n".join(self.background)).strip("\n")


def _cells(row: str) -> list[str]:
    inner = row.strip()[1:]
    inner = inner[:-1] if inner.endswith("|") else inner
    return [c.strip() for c in re.split(r"(?<!\\)\|", inner)]


def parse(source: str) -> FeatureFile:
    ff = FeatureFile()
    feature_tags: list[str] = []
    rule_tags: list[str] = []
    pending: list[str] = []
    pending_lines: list[int] = []
    block: str | None = None  # "background" | "scenario" | "examples"
    current: Scenario | None = None
    in_rule = False
    rule_title = ""
    rule_background: list[str] = []  # the Background of the current Rule
    background = ff.background  # where Background lines go: the Feature's or a Rule's
    table: str | None = None  # "step" | "examples-header" | "examples-row"
    width = 0
    fence: str | None = None
    fence_line = 0
    description_allowed = False

    def problem(line: int, rule: str, message: str) -> None:
        ff.problems.append((line, Finding(rule, ERROR, message)))

    def keep(raw: str) -> None:
        if block == "background":
            background.append(raw)
        elif current is not None and block in ("scenario", "examples"):
            current.lines.append(raw)

    source = source.removeprefix("\ufeff")
    for lineno, raw in enumerate(source.replace("\r\n", "\n").split("\n"), 1):
        s = raw.strip()
        if fence:
            keep(raw)
            if s.startswith(fence):
                fence = None
            elif current is not None and block == "scenario":
                current.step_args.append(raw)
            continue
        if not s:
            continue
        if s.startswith("#"):
            if (lang := _LANGUAGE.match(s)) and lang.group(1).lower() not in ("en", "en-us"):
                problem(lineno, "gherkin-language", "Only English Gherkin keywords are checked.")
            continue
        if s.startswith("@"):
            tags = s.split()
            if any(t.startswith("#") for t in tags):  # "@tag # comment"
                tags = tags[: next(i for i, t in enumerate(tags) if t.startswith("#"))]
            if not all(t.startswith("@") and len(t) > 1 for t in tags):
                problem(lineno, "gherkin-structure", "A tag line may contain only @tags.")
            pending += [t for t in tags if t.startswith("@")]
            pending_lines.append(lineno)
            continue

        if h := _HEADER.match(s):
            keyword, title = h.group(1), h.group(2).strip()
            table, width, description_allowed = None, 0, True
            if keyword != "Feature" and ff.name is None:
                block = None
                problem(lineno, "gherkin-structure", "A feature file must start with 'Feature:'.")
            if keyword == "Feature":
                if ff.name is not None:
                    problem(lineno, "gherkin-structure", "Only one Feature per file.")
                ff.name, feature_tags, block, current = title, pending, None, None
                ff.header_tag_lines += pending_lines
            elif keyword == "Rule":
                rule_tags, block, current = pending, None, None
                ff.header_tag_lines += pending_lines
                in_rule, rule_background, rule_title = True, [], title
            elif keyword == "Background":
                block, current = "background", None
                background = rule_background if in_rule else ff.background
                background.append(raw)
            elif keyword in ("Examples", "Scenarios"):
                if current is None or not current.outline or block not in ("scenario", "examples"):
                    problem(lineno, "gherkin-structure", "Examples belong to a Scenario Outline.")
                else:
                    block, table = "examples", "examples-header"
                    current.lines.append(raw)
                    current.examples.append([])
                    current.examples_lines.append(lineno)
                    current.tags += pending  # tags on Examples count for the scenario
                    current.tag_lines += pending_lines
            else:
                current = Scenario(
                    name=title,
                    line=lineno,
                    tags=[*feature_tags, *rule_tags, *pending],
                    tag_lines=list(pending_lines),
                    outline=keyword in ("Scenario Outline", "Scenario Template"),
                    rule_lines=rule_background,
                    rule=rule_title,
                )
                current.lines.append(raw)
                ff.scenarios.append(current)
                block = "scenario"
                if not title:
                    problem(lineno, "gherkin-structure", "The scenario has no name.")
            pending, pending_lines = [], []
            continue

        if pending:
            problem(pending_lines[-1], "gherkin-structure", "Tags must come before a header.")
            pending, pending_lines = [], []

        if st := _STEP.match(s):
            description_allowed = False
            if block == "examples":
                problem(lineno, "gherkin-structure", "Steps cannot follow Examples.")
                continue
            if block not in ("scenario", "background"):
                problem(
                    lineno, "gherkin-structure", "A step must be inside a Scenario or Background."
                )
                continue
            keep(raw)
            if current is not None and block == "scenario":
                current.steps.append(Step(st.group(1), (st.group(2) or "").strip(), lineno))
            table = "step"
            width = 0
            continue

        if s.startswith("|"):
            description_allowed = False
            cells = _cells(s)
            keep(raw)
            if table == "examples-header":
                current.examples[-1] = cells
                table, width = "examples-row", len(cells)
            elif table in ("examples-row", "step"):
                if width and len(cells) != width:
                    problem(
                        lineno,
                        "gherkin-table",
                        f"This row has {len(cells)} cells; expected {width}.",
                    )
                width = width or len(cells)
                if table == "step" and current is not None and block == "scenario":
                    current.step_args.append(s)
            else:
                problem(lineno, "gherkin-structure", "A table must follow a step or Examples.")
            continue

        if s.startswith(('"""', "```")):
            description_allowed = False
            if table != "step" or width:
                problem(lineno, "gherkin-structure", "A doc string must follow a step.")
            fence, fence_line = s[:3], lineno
            keep(raw)
            table = None
            continue

        if description_allowed:
            continue  # free text describing the feature, rule or scenario
        problem(
            lineno,
            "gherkin-structure",
            f"Unexpected line '{s[:40]}'; expected a step (Given, When, Then, And, But).",
        )

    if fence:
        ff.problems.append(
            (fence_line, Finding("gherkin-structure", ERROR, "This doc string is never closed."))
        )
    if pending:
        ff.problems.append(
            (
                pending_lines[-1],
                Finding("gherkin-structure", ERROR, "Tags with nothing after them."),
            )
        )
    if ff.name is None and not ff.problems:
        ff.problems.append((1, Finding("gherkin-structure", ERROR, "No 'Feature:' in this file.")))
    for scenario in ff.scenarios:
        scenario.findings += _scenario_findings(scenario)
    for sc in ff.scenarios:
        sc.background = ff.background_text()
        sc.rule_background = textwrap.dedent("\n".join(sc.rule_lines)).strip("\n")
    return ff


def _scenario_findings(sc: Scenario) -> list[Finding]:
    out: list[Finding] = []
    if not sc.steps:
        return [Finding("gherkin-empty", ERROR, "The scenario has no steps.")]
    phase, previous, warned = -1, None, False
    for step in sc.steps:
        keyword = step.keyword
        if keyword == "*":  # a step with no Given/When/Then meaning
            continue
        if keyword in ("And", "But"):
            if previous is None:
                out.append(
                    Finding(
                        "gherkin-step-order",
                        ERROR,
                        f"The first step cannot start with '{keyword}'.",
                    )
                )
                previous = "Given"
            keyword = previous
        rank = _PHASE[keyword]
        if keyword == "Given" and phase > 0:
            out.append(
                Finding(
                    "gherkin-step-order",
                    ERROR,
                    f"'Given' on line {step.line} comes after When/Then.",
                )
            )
        elif keyword == "When" and phase == 2 and not warned:
            out.append(
                Finding(
                    "gherkin-multiple-cycles",
                    WARNING,
                    f"'When' on line {step.line} starts a second When/Then cycle; "
                    "consider a separate scenario.",
                )
            )
            warned = True
        phase, previous = max(phase, rank), keyword
    if not any(_effective(sc.steps, i) == "Then" for i in range(len(sc.steps))):
        out.append(Finding("gherkin-no-then", ERROR, "The scenario has no 'Then' step."))
    if sc.outline:
        if not sc.examples:
            out.append(Finding("gherkin-outline", ERROR, "A Scenario Outline needs Examples."))
        else:
            used = {p for st in sc.steps for p in _PLACEHOLDER.findall(st.text)}
            used |= {p for arg in sc.step_args for p in _PLACEHOLDER.findall(arg)}
            for header, line in zip(sc.examples, sc.examples_lines, strict=True):
                missing = sorted(used - set(header))
                if missing:
                    names = ", ".join(f"<{m}>" for m in missing)
                    out.append(
                        Finding(
                            "gherkin-outline",
                            ERROR,
                            f"The Examples on line {line} have no column for {names}.",
                        )
                    )
    return out


def _effective(steps: list[Step], i: int) -> str:
    for step in reversed(steps[: i + 1]):
        if step.keyword in _PHASE:
            return step.keyword
    return "Given"
