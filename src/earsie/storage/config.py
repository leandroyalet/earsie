from __future__ import annotations

import difflib
import json
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..core import policy as pol
from ..core import quality
from ..core.model import ERROR, OFF, WARNING
from ..core.rules import CONFIGURABLE_RULES
from .files import repo_lock, write_text_atomic

CONFIG_NAME = "earsie.toml"
# Version of earsie.toml and the workspace layout this earsie understands.
# 1: state (ids.json, tickets/) in .earsie/ under the root; 2: in the root.
FORMAT = 2
STATE_IN_ROOT = 2
REQUIREMENTS_DIR = "requirements"
FOLDER_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]*$")
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
LOCAL_KEY = "LOC"


class ConfigError(Exception):
    pass


def toml_string(text: str) -> str:
    """A TOML basic string. JSON's are, except that JSON escapes characters
    beyond the BMP as surrogate pairs, which TOML refuses (keep them as they
    are), and leaves DEL, which TOML refuses raw, unescaped."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


@dataclass(frozen=True)
class Component:
    folder: str
    prefix: str
    subjects: tuple[str, ...]
    repos: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    root: Path
    product: str
    product_subjects: tuple[str, ...]
    sources_dir: Path
    components: tuple[Component, ...]
    rule_severity: dict[str, str] = field(default_factory=dict)
    vague_extra: tuple[str, ...] = ()
    vague_ignore: tuple[str, ...] = ()
    local_key: str = LOCAL_KEY
    github_repos: dict[str, str] = field(default_factory=dict)  # key -> "owner/repo"
    linear_teams: tuple[str, ...] = ()
    policies: dict[str, pol.Policy] = field(default_factory=lambda: dict(pol.BUILTIN))
    policy_rules: tuple[pol.PolicyRule, ...] = ()
    default_policy: str = pol.DEFAULT
    ticket_policies: dict[str, str] = field(default_factory=dict)
    quality_weights: dict[str, int] = field(default_factory=lambda: dict(quality.DEFAULT_WEIGHTS))
    quality_pass_score: int = quality.DEFAULT_PASS_SCORE
    quality_disabled: tuple[str, ...] = ()
    format: int = 1
    scope: str = "project"  # "user" or "project"; see storage/workspace.py
    workspace: str | None = None  # a user workspace's name
    resolved_by: str = ""

    @property
    def requirements_dir(self) -> Path:
        return self.root / REQUIREMENTS_DIR

    @property
    def state_dir(self) -> Path:
        """Where the ID counters, local tickets and the lock are kept."""
        return self.root if self.format >= STATE_IN_ROOT else self.root / ".earsie"

    @property
    def layout(self) -> str:
        """ "user", "project", or "legacy" for earsie.toml at a repository's root."""
        return "legacy" if self.format < STATE_IN_ROOT else self.scope

    @property
    def project_dir(self) -> Path | None:
        """The repository a project workspace is kept in."""
        if self.scope != "project":
            return None
        return self.root if self.layout == "legacy" else self.root.parent

    @property
    def subjects(self) -> tuple[str, ...]:
        out = list(self.product_subjects)
        for c in self.components:
            out.extend(c.subjects)
        return tuple(dict.fromkeys(out))

    def subjects_for(self, folder: str | None) -> tuple[str, ...]:
        """The subjects a requirement in a component folder may use: the
        component's own and the product's. Any declared one outside a component."""
        comp = next((c for c in self.components if c.folder == folder), None)
        if comp is None:
            return self.subjects
        return tuple(dict.fromkeys((*comp.subjects, *self.product_subjects)))

    def folder_of(self, path: Path) -> str | None:
        """The component folder a requirements file is in, if any."""
        try:
            parts = path.resolve().relative_to(self.requirements_dir.resolve()).parts
        except ValueError:
            return None
        return parts[0] if len(parts) > 1 else None

    @property
    def prefixes(self) -> frozenset[str]:
        return frozenset(c.prefix for c in self.components)

    @property
    def github_keys(self) -> frozenset[str]:
        return frozenset(self.github_repos)

    def github_key(self, repo: str) -> str | None:
        return next((k for k, r in self.github_repos.items() if r.lower() == repo.lower()), None)

    def component(self, folder: str) -> Component | None:
        return next((c for c in self.components if c.folder == folder), None)


def _strings(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where} must be a list of strings")
    return tuple(" ".join(v.split()) for v in value if v.strip())


def _table(value: object, where: str) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a table")
    return value


def _tables(value: object, where: str) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise ConfigError(f"{where} must be a list of tables, written [[...]]")
    return value


def load(root: Path) -> Config:
    path = root / CONFIG_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path} cannot be read: {e}") from e
    return parse(root, text)


def interrupted_move(cfg: Config) -> str | None:
    """Why this workspace cannot be used as it is: a move into .earsie/ that
    stopped halfway, with requirements/ moved and earsie.toml not."""
    if cfg.layout != "legacy" or cfg.requirements_dir.exists():
        return None
    moved = cfg.state_dir / REQUIREMENTS_DIR
    if not moved.is_dir():
        return None
    return (
        f"{moved} exists but {cfg.root / CONFIG_NAME} is still at the repository's root: "
        "a move into .earsie/ was interrupted. Run 'earsie migrate --to project --yes' to "
        "finish it."
    )


def lock(cfg: Config, timeout: float | None = None):
    """The workspace's lock, held by every command that changes it. A project
    workspace's is in its repository's git folder; a user workspace's is in its
    state directory, never in the repository of the directory it is used from."""
    return repo_lock(cfg.root, timeout, state_dir=cfg.state_dir, git=cfg.scope == "project")


def load_location(location) -> Config:
    """The configuration of a workspace found by storage/workspace.py."""
    cfg = load(location.root)
    return replace(cfg, scope=location.scope, workspace=location.name,
                   resolved_by=location.reason)  # fmt: skip


def parse(root: Path, text: str) -> Config:
    """A Config from the text of earsie.toml; every problem is a ConfigError."""
    path = root / CONFIG_NAME
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from e

    version = data.get("format", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ConfigError(f"{path}: format must be a positive whole number")
    if version > FORMAT:
        raise ConfigError(
            f"{path}: written for a newer earsie (format {version}, this one reads up to "
            f"{FORMAT}); upgrade earsie"
        )

    product = _table(data.get("product", {}), f"{path}: [product]")
    name = product.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"{path}: [product] name is required")

    components: list[Component] = []
    for i, raw in enumerate(_tables(data.get("components", []), f"{path}: components"), 1):
        where = f"{path}: components[{i}]"
        folder, prefix = raw.get("folder", ""), raw.get("prefix", "")
        if not isinstance(folder, str) or not FOLDER_RE.match(folder):
            raise ConfigError(f"{where} folder must be lower-case letters, digits and hyphens")
        if not isinstance(prefix, str) or not PREFIX_RE.match(prefix):
            raise ConfigError(f"{where} prefix must be upper-case letters and digits")
        subjects = _strings(raw.get("subjects", []), f"{where} subjects")
        if not subjects:
            raise ConfigError(f'{where} needs at least one subject phrase, e.g. "the {folder}"')
        components.append(
            Component(folder, prefix, subjects, _strings(raw.get("repos", []), f"{where} repos"))
        )
    for attr in ("folder", "prefix"):
        seen = [getattr(c, attr) for c in components]
        dupes = sorted({s for s in seen if seen.count(s) > 1})
        if dupes:
            raise ConfigError(f"{path}: duplicate component {attr}: {', '.join(dupes)}")

    severities = {}
    for rule, sev in _table(data.get("rules", {}), f"{path}: [rules]").items():
        if rule not in CONFIGURABLE_RULES:
            near = difflib.get_close_matches(rule, CONFIGURABLE_RULES, n=1)
            hint = f"; did you mean '{near[0]}'?" if near else ""
            raise ConfigError(
                f"{path}: [rules] unknown rule '{rule}'{hint} EARS syntax and format rules "
                "are always errors; see 'earsie config' for the rules that can be set"
            )
        if not isinstance(sev, str) or sev not in (OFF, WARNING, ERROR):
            raise ConfigError(f'{path}: [rules] {rule} must be "off", "warning" or "error"')
        severities[rule] = sev

    # Written by init; the default when it is missing differs by format.
    sources = data.get(
        "sources_dir", "sources" if version >= STATE_IN_ROOT else f"~/.earsie/{name}/sources"
    )
    if not isinstance(sources, str):
        raise ConfigError(f"{path}: sources_dir must be a string")
    sources_path = Path(sources).expanduser()
    if not sources_path.is_absolute():
        sources_path = root / sources_path

    local_key, github_repos, linear_teams = _providers(
        _table(data.get("providers", {}), f"{path}: [providers]"), path
    )
    taken = {c.prefix for c in components}
    for key in (local_key, *github_repos):
        if key in taken:
            raise ConfigError(
                f"{path}: ticket key '{key}' is also a component prefix; the two kinds of ID "
                "must not be confused"
            )
        taken.add(key)

    policies, rules, default, overrides = _policies(data, path)

    vague = _table(data.get("vague_terms", {}), f"{path}: [vague_terms]")
    weights, pass_score, disabled = _quality(data, path)
    return Config(
        root=root,
        product=name.strip(),
        product_subjects=_strings(product.get("subjects", []), f"{path}: [product] subjects"),
        sources_dir=sources_path,
        components=tuple(components),
        rule_severity=severities,
        vague_extra=_strings(vague.get("extra", []), f"{path}: [vague_terms] extra"),
        vague_ignore=_strings(vague.get("ignore", []), f"{path}: [vague_terms] ignore"),
        local_key=local_key,
        github_repos=github_repos,
        linear_teams=linear_teams,
        policies=policies,
        policy_rules=rules,
        default_policy=default,
        ticket_policies=overrides,
        quality_weights=weights,
        quality_pass_score=pass_score,
        quality_disabled=disabled,
        format=version,
    )


def _hint(name: str, known) -> str:
    near = difflib.get_close_matches(name, list(known), n=1)
    return f"; did you mean '{near[0]}'?" if near else ""


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _quality(data: dict, path: Path) -> tuple[dict[str, int], int, tuple[str, ...]]:
    """[quality]: how 'earsie assess' and 'earsie compare' score requirements."""
    table = _table(data.get("quality", {}), f"{path}: [quality]")
    for key in table:
        if key not in ("weights", "pass_score", "disable"):
            raise ConfigError(
                f"{path}: [quality] unknown key '{key}'"
                f"{_hint(key, ('weights', 'pass_score', 'disable'))}"
            )
    weights = dict(quality.DEFAULT_WEIGHTS)
    for name, value in _table(table.get("weights", {}), f"{path}: [quality.weights]").items():
        if name not in quality.DIMENSIONS:
            raise ConfigError(
                f"{path}: [quality.weights] unknown dimension '{name}'"
                f"{_hint(name, quality.DIMENSIONS)} The dimensions are: "
                f"{', '.join(quality.DIMENSIONS)}"
            )
        if not _whole(value) or value < 0:
            raise ConfigError(f"{path}: [quality.weights] {name} must be a whole number, 0 or more")
        weights[name] = value
    if not any(weights.values()):
        raise ConfigError(f"{path}: [quality.weights] at least one weight must be above 0")
    pass_score = table.get("pass_score", quality.DEFAULT_PASS_SCORE)
    if not _whole(pass_score) or not 0 <= pass_score <= 100:
        raise ConfigError(f"{path}: [quality] pass_score must be a whole number from 0 to 100")
    disabled = _strings(table.get("disable", []), f"{path}: [quality] disable")
    for rule in disabled:
        if rule not in quality.RULES:
            raise ConfigError(
                f"{path}: [quality] disable: unknown quality rule '{rule}'"
                f"{_hint(rule, quality.RULES)} EARS rules are not part of the quality score"
            )
    return weights, pass_score, tuple(dict.fromkeys(disabled))


def _policies(data: dict, path: Path):
    policies = dict(pol.BUILTIN)
    for name, raw in _table(data.get("policies", {}), f"{path}: [policies]").items():
        where = f"{path}: [policies.{name}]"
        if not isinstance(raw, dict):
            raise ConfigError(f"{where} must be a table")
        if name in pol.BUILTIN:
            raise ConfigError(
                f"{where}: '{name}' is built in and cannot be redefined; give your policy "
                "another name (and set default_policy to use it by default)"
            )
        unknown = set(raw) - {"ears", "gherkin"}
        if unknown:
            raise ConfigError(f"{where}: unknown key {', '.join(sorted(unknown))}")
        needs = {k: raw.get(k, pol.OPTIONAL) for k in ("ears", "gherkin")}
        for k, v in needs.items():
            if not isinstance(v, str) or v not in pol.NEEDS:
                raise ConfigError(f'{where} {k} must be "required", "optional" or "none"')
        if needs["gherkin"] == pol.REQUIRED and needs["ears"] == pol.NONE:
            raise ConfigError(
                f'{where}: gherkin = "required" needs requirements to cover, but ears = "none"; '
                'set ears to "required" or "optional"'
            )
        policies[name] = pol.Policy(name, needs["ears"], needs["gherkin"])

    def known(name: object, where: str) -> str:
        if not isinstance(name, str) or name not in policies:
            raise ConfigError(
                f"{where}: unknown policy {name!r}; defined: {', '.join(sorted(policies))}"
            )
        return name

    default = known(data.get("default_policy", pol.DEFAULT), f"{path}: default_policy")
    rules = []
    for i, raw in enumerate(_tables(data.get("policy_rules", []), f"{path}: policy_rules"), 1):
        where = f"{path}: [[policy_rules]] {i}"
        match = raw.get("match", {})
        if not isinstance(match, dict):
            raise ConfigError(f'{where}: match must be a table, e.g. {{ labels_any = ["spec"] }}')
        for key, value in match.items():
            expected = pol.MATCH_KEYS.get(key)
            if expected is None:
                raise ConfigError(
                    f"{where}: unknown match key '{key}'; use: {', '.join(pol.MATCH_KEYS)}"
                )
            if not isinstance(value, expected) or (
                expected is list and not all(isinstance(v, str) for v in value)
            ):
                kind = {list: "a list of strings", bool: "true or false", str: "a string"}
                raise ConfigError(f"{where}: {key} must be {kind[expected]}")
        rules.append(pol.PolicyRule(dict(match), known(raw.get("policy"), where)))

    overrides = {}
    for key, raw in _table(data.get("tickets", {}), f"{path}: [tickets]").items():
        where = f'{path}: [tickets."{key}"]'
        if not isinstance(raw, dict):
            raise ConfigError(f"{where} must be a table")
        overrides[key] = known(raw.get("policy"), where)
    return policies, tuple(rules), default, overrides


def _providers(data: dict, path: Path) -> tuple[str, dict[str, str], tuple[str, ...]]:
    local = _table(data.get("local", {}), f"{path}: [providers.local]").get("key", LOCAL_KEY)
    if not isinstance(local, str) or not PREFIX_RE.match(local):
        raise ConfigError(f"{path}: [providers.local] key must be upper-case letters and digits")

    linear = _table(data.get("linear", {}), f"{path}: [providers.linear]")
    teams = _strings(linear.get("teams", []), f"{path}: [providers.linear] teams")
    for team in teams:
        if not PREFIX_RE.match(team):
            raise ConfigError(f"{path}: [providers.linear] team '{team}' is not a team key")
        if team == local:
            raise ConfigError(
                f"{path}: [providers.linear] team '{team}' is also the key of local tickets; "
                "change [providers.local] key"
            )

    repos: dict[str, str] = {}
    github = _table(data.get("github", {}), f"{path}: [providers.github]")
    for i, raw in enumerate(
        _tables(github.get("repos", []), f"{path}: [providers.github] repos"), 1
    ):
        where = f"{path}: [[providers.github.repos]] {i}"
        repo, key = raw.get("repo", ""), raw.get("key", "")
        if not isinstance(repo, str) or not REPO_RE.match(repo):
            raise ConfigError(f"{where}: repo must look like 'owner/name'")
        if not isinstance(key, str) or not PREFIX_RE.match(key):
            raise ConfigError(f"{where}: key must be upper-case letters and digits, e.g. 'BGH'")
        if key in repos or key == local or key in teams:
            raise ConfigError(f"{where}: key '{key}' is already used")
        if any(r.lower() == repo.lower() for r in repos.values()):
            raise ConfigError(f"{where}: repo '{repo}' is listed twice")
        repos[key] = repo
    return local, repos, teams


def render(name: str, sources_dir: str, components: list[Component]) -> str:
    """Text of a new earsie.toml."""
    q = toml_string
    lines = [
        "# earsie configuration. This file marks the root of an earsie workspace.",
        f"format = {FORMAT}",
        "",
        "# Where imported issue snapshots are stored, relative to this file's",
        "# directory or absolute. In a project workspace a path inside it is",
        "# committed with it; a path outside is not.",
        f"sources_dir = {q(sources_dir)}",
        "",
        "[product]",
        f"name = {q(name)}",
        "# Subject phrases that refer to the whole product, allowed in any requirement.",
        "subjects = []",
        "",
        "# One block per component. `folder` is its directory under requirements/,",
        "# `prefix` is used for IDs of requirements with no source issue, and",
        '# `subjects` are the phrases allowed before "shall".',
    ]
    for c in components:
        lines += [
            "[[components]]",
            f"folder = {q(c.folder)}",
            f"prefix = {q(c.prefix)}",
            f"subjects = [{', '.join(q(s) for s in c.subjects)}]",
            "repos = []",
            "",
        ]
    lines += [
        "# Ticket policies: whether a ticket needs EARS requirements and Gherkin",
        '# scenarios ("required", "optional" or "none"). The first matching rule wins;',
        '# "default" (both optional) applies otherwise. Uncomment to use.',
        "# [policies.epic]",
        '# ears = "optional"',
        '# gherkin = "none"',
        "# [policies.story]",
        '# ears = "required"',
        '# gherkin = "required"',
        "# [[policy_rules]]",
        "# match = { has_children = true }",
        '# policy = "epic"',
        "# [[policy_rules]]",
        '# match = { labels_any = ["acceptance"] }',
        '# policy = "story"',
        "",
        "[rules]",
        '# Quality rules can be set to "off", "warning" or "error".',
        "# EARS syntax and file-format rules are always errors.",
        '# vague-term = "warning"',
        '# multiple-shall = "warning"',
        '# joined-response = "warning"',
        '# unmeasurable = "warning"',
        '# escape-clause = "warning"',
        '# negative-ubiquitous = "warning"',
        '# pronoun = "warning"',
        '# passive-voice = "warning"',
        '# misplaced-clause = "warning"',
        "# Where EARS reaches its limits (see the README):",
        '# multiple-sentences = "warning"',
        '# multiple-triggers = "warning"',
        '# too-many-conditions = "warning"',
        '# formula = "warning"',
        '# constraint = "warning"',
        '# decision-table = "warning"',
        '# state-machine = "warning"',
        '# duplicate-requirement = "warning"',
        '# source-changed = "warning"',
        '# snapshot-missing = "warning"',
        '# approval-unrecorded = "warning"',
        '# policy-ears-missing = "warning"',
        '# policy-gherkin-missing = "warning"',
        "",
        "[vague_terms]",
        "# Words added to, or removed from, the built-in vague-term list.",
        "extra = []",
        "ignore = []",
        "",
        "# How 'earsie assess' and 'earsie compare' score requirement quality (see the",
        "# README). The weights are relative and need not add up to 100; 0 leaves a",
        "# dimension out of the score. `disable` lists quality rules to skip.",
        "# [quality]",
        f"# pass_score = {quality.DEFAULT_PASS_SCORE}",
        "# disable = []",
        "# [quality.weights]",
        *(f"# {d} = {w}" for d, w in quality.DEFAULT_WEIGHTS.items()),
        "",
    ]
    return "\n".join(lines)


def add_component(root: Path, component: Component) -> None:
    """Append a [[components]] block to earsie.toml, keeping the rest of the file as written."""
    path = root / CONFIG_NAME
    cfg = load(root)
    if cfg.component(component.folder):
        raise ConfigError(f"component folder '{component.folder}' already exists")
    if component.prefix in cfg.prefixes:
        raise ConfigError(f"component prefix '{component.prefix}' is already used")
    q = json.dumps
    block = [
        "[[components]]",
        f"folder = {q(component.folder)}",
        f"prefix = {q(component.prefix)}",
        f"subjects = [{', '.join(q(s) for s in component.subjects)}]",
        "repos = []",
        "",
    ]
    lines = path.read_text(encoding="utf-8").split("\n")
    # Before the first table that is not a component, so the blocks stay together.
    at = next(
        (
            i
            for i, line in enumerate(lines)
            if line.startswith("[") and not line.startswith(("[[components]]", "[product]"))
        ),
        len(lines),
    )
    lines[at:at] = block
    text = "\n".join(lines)
    try:
        parse(root, text)  # before writing: earsie.toml is never left broken
    except ConfigError as e:
        raise ConfigError(
            f"{e}\nNothing was changed. earsie.toml declares its components in a way "
            "add-component cannot extend; add the [[components]] block by hand"
        ) from e
    write_text_atomic(path, text)
