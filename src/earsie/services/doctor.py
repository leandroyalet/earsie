"""What `earsie doctor` checks. Nothing here changes a file or a tracker."""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from .. import __version__, providers
from ..providers.base import ProviderError
from ..storage import config, tickets, workspace
from . import install

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Check:
    status: str
    name: str
    detail: str


def _writable(path: Path) -> bool:
    probe = path
    while not probe.exists():
        probe = probe.parent
    return os.access(probe, os.W_OK)


def run(
    start: Path | None = None, online: bool = False, selected: str | None = None
) -> list[Check]:
    out: list[Check] = []
    add = lambda status, name, detail="": out.append(Check(status, name, detail))  # noqa: E731

    v = sys.version_info
    add(OK if v >= (3, 11) else FAIL, "python", f"{v.major}.{v.minor}.{v.micro}")
    add(OK, "earsie", __version__)

    skill_state, detail = install.state(install.user_dir())
    messages = {
        "current": (OK, f"{install.user_dir()} ({detail})"),
        "missing": (WARN, "not installed for your user; run 'earsie install'"),
        "outdated": (WARN, f"outdated ({detail}); run 'earsie install'"),
        "edited": (WARN, f"{detail}; 'earsie install --force' replaces it"),
    }
    add(*messages[skill_state][:1], "skill", messages[skill_state][1])

    try:
        location = workspace.resolve(start, selected)
    except config.ConfigError as e:
        add(WARN, "workspace", str(e))
        return out
    root = location.root
    try:
        cfg = config.load_location(location)
    except config.ConfigError as e:
        add(FAIL, "earsie.toml", str(e))
        return out
    if why := config.interrupted_move(cfg):
        add(FAIL, "workspace", why)
        return out
    named = f" '{cfg.workspace}'" if cfg.workspace else ""
    add(OK, "workspace", f"{cfg.scope} workspace{named} in {root} ({cfg.resolved_by})")
    add(OK, "earsie.toml", f"{root / config.CONFIG_NAME} (format {cfg.format})")
    if cfg.layout == "legacy":
        add(WARN, "layout", "old layout, earsie.toml at the repository's root: 'earsie migrate "
            "--to user' copies it to a user workspace, 'earsie migrate --to project' moves it "
            "into .earsie/")  # fmt: skip

    # With the same name in both places, Claude Code runs the personal skill
    # (~/.claude/skills), so a project copy only matters when there is none.
    project = install.project_dir(cfg.project_dir or root)
    project_state, detail = install.state(project) if cfg.project_dir else ("missing", "")
    shadowed = skill_state != "missing"
    if project_state != "missing" and shadowed:
        status = OK if project_state == "current" else WARN
        add(
            status,
            "project skill",
            f"{project} ({detail}); not used: your user-level skill takes precedence"
            + ("" if status == OK else f"; delete {project} if you do not need it"),
        )
    elif project_state == "outdated":
        add(WARN, "project skill", f"outdated ({detail}); run 'earsie init --update-skill'")
    elif project_state == "edited":
        add(WARN, "project skill", f"{detail}; this copy is the one Claude Code uses here")
    elif project_state == "current":
        add(OK, "project skill", str(project))

    add(
        OK if _writable(cfg.sources_dir) else FAIL,
        "sources_dir",
        str(cfg.sources_dir) + ("" if _writable(cfg.sources_dir) else " is not writable"),
    )
    counters = cfg.state_dir / "ids.json"
    if counters.exists():
        try:
            json.loads(counters.read_text())
            add(OK, "id counters", str(counters))
        except ValueError:
            add(FAIL, "id counters", f"{counters} is not valid JSON; IDs could be reused")

    from .check import check_repo

    report = check_repo(cfg)
    add(
        WARN if report.errors else OK,
        "requirements",
        f"{len(report.results)} requirements, {len(report.scenarios)} scenarios: "
        f"{report.errors} errors, {report.warnings} warnings",
    )

    stored = {t.provider for t in tickets.load_all(cfg)}
    uses_linear = bool(cfg.linear_teams) or "linear" in stored
    uses_github = bool(cfg.github_repos) or "github" in stored
    if uses_linear or os.environ.get("LINEAR_API_KEY"):
        has_key = bool(os.environ.get("LINEAR_API_KEY", "").strip())
        add(OK if has_key else WARN, "linear", "LINEAR_API_KEY is set" if has_key
            else "LINEAR_API_KEY is not set; fetch and publish cannot reach Linear "
                 "(issues read elsewhere can be stored with 'earsie import')")  # fmt: skip
    if uses_github:
        if any(os.environ.get(v, "").strip() for v in ("GITHUB_TOKEN", "GH_TOKEN")):
            add(OK, "github", "token set in the environment")
        elif shutil.which("gh"):
            add(OK, "github", "the GitHub CLI will provide the token")
        else:
            add(WARN, "github", "no GITHUB_TOKEN, GH_TOKEN or 'gh'; GitHub cannot be reached")

    if online:
        for name, used in (("linear", uses_linear), ("github", uses_github)):
            if not used:
                continue
            try:
                providers.get(cfg, name).check_access()
                add(OK, f"{name} access", "credentials accepted")
            except ProviderError as e:
                add(FAIL, f"{name} access", str(e))
    return out
