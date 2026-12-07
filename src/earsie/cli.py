from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Annotated

import typer
from typer.core import TyperGroup

from .core.ears import ORDER, PATTERNS, build
from .core.model import ERROR, Finding
from .providers.base import AuthError, Conflict, Invalid, ProviderError
from .services import requirements as reqs
from .services import tickets as ticket_service
from .services.check import Report, Result, check_repo, check_sentence
from .storage import config, tickets, workspace
from .storage import requirements as store
from .storage.files import LockTimeout, write_text_atomic

# ---------------------------------------------------------------- output
#
# The output contract (README › JSON output). With --json, stdout holds one
# JSON object and nothing else. "success" is true exactly when the exit code
# is 0. A command that stops before it has a result says why under "error",
# as {"code", "message"}; findings are part of a result, never an "error".
# Exit codes: 0 done, 1 findings or a refusal, 2 a wrong request or a broken
# repo, 3 the tracker or the network.

USAGE, NOT_FOUND, CONFIG, DATA = "usage", "not_found", "config", "data"
REFUSED, CONFLICT, TRACKER, AUTH = "refused", "conflict", "tracker", "auth"
INTERNAL = "internal"  # a bug in earsie
EXIT_CODES = {
    USAGE: 2, NOT_FOUND: 2, CONFIG: 2, DATA: 2, REFUSED: 1, CONFLICT: 1, TRACKER: 3, AUTH: 3,
    INTERNAL: 4,
}  # fmt: skip

_json_output = False  # set from the arguments of each invocation, by _Group
_Json = Annotated[bool, typer.Option("--json", help="One JSON object on stdout.")]


def _emit(payload: dict, code: int = 0) -> typer.Exit:
    """Print the JSON result; the caller raises what this returns."""
    typer.echo(json.dumps({"success": code == 0, **payload}, indent=2, ensure_ascii=False))
    return typer.Exit(code)


def _fail(message: str, code: str = USAGE) -> typer.Exit:
    if _json_output:
        return _emit({"error": {"code": code, "message": message}}, EXIT_CODES[code])
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(EXIT_CODES[code])


def _provider_fail(error: ProviderError) -> typer.Exit:
    """A wrong request (2), a refusal (1), a missing or rejected credential (3, auth),
    or another tracker or network failure (3)."""
    if isinstance(error, Invalid):
        return _fail(str(error), USAGE)
    if isinstance(error, Conflict):
        return _fail(str(error), CONFLICT)
    return _fail(str(error), AUTH if isinstance(error, AuthError) else TRACKER)


def _is_exit(error: BaseException) -> bool:
    """Click's own control flow (Exit, Abort): not a failure to report."""
    return any(c.__name__ in ("Exit", "Abort", "ClickException") for c in type(error).__mro__)


def _is_usage_error(error: Exception) -> bool:
    # Typer ships its own copy of click, so the class is matched by name.
    return any(c.__name__ == "UsageError" for c in type(error).__mro__)


# Commands that never change the repo. Every other one holds the repo's lock,
# so commands run in parallel (as agents do) cannot lose a write or reuse an ID.
_READ_ONLY = {
    "check", "list", "status", "export", "config", "doctor", "projects", "init", "install",
    "assess", "compare",
    "ticket show", "ticket list",
    "workspace",  # changes the user's settings, not a workspace
}  # fmt: skip


def _lock_for(args: list[str]):
    import contextlib

    name = " ".join(args[:2]) if args[:1] in (["ticket"], ["scenario"]) else " ".join(args[:1])
    if not name or name in _READ_ONLY or "--help" in args:
        return contextlib.nullcontext()
    try:
        cfg = config.load_location(workspace.resolve(selected=_selected))
    except config.ConfigError:
        return contextlib.nullcontext()  # the command reports it, if it needs a workspace
    return config.lock(cfg)


class _Group(TyperGroup):
    """Turns the errors any command can meet into a message and an exit code."""

    def invoke(self, ctx):
        global _json_output, _selected
        args = [*getattr(ctx, "_protected_args", getattr(ctx, "protected_args", [])), *ctx.args]
        _json_output = "--json" in args
        _selected = ctx.params.get("workspace_")
        try:
            with _lock_for(args):
                return super().invoke(ctx)
        except LockTimeout as e:
            raise _fail(str(e), CONFLICT) from e
        except ProviderError as e:
            raise _provider_fail(e) from e
        except config.ConfigError as e:
            raise _fail(str(e), CONFIG) from e
        except tickets.TicketError as e:
            raise _fail(str(e), e.code) from e
        except reqs.NotFoundError as e:
            raise _fail(str(e), NOT_FOUND) from e
        except (store.StoreError, UnicodeDecodeError) as e:
            raise _fail(str(e), DATA) from e
        except OSError as e:  # a file that cannot be read or written
            raise _fail(str(e), DATA) from e
        except Exception as e:
            if _is_usage_error(e) or _is_exit(e):
                if _json_output and _is_usage_error(e):
                    raise _fail(e.format_message()) from e
                raise
            if _json_output:  # still one JSON object; without --json the traceback shows
                raise _fail(f"{type(e).__name__}: {e} (a bug in earsie; please report it)",
                            INTERNAL) from e  # fmt: skip
            raise


app = typer.Typer(
    cls=_Group,
    no_args_is_help=True,
    add_completion=False,
    help="Validate, author and organize software requirements written in EARS.",
)


def _version(value: bool) -> None:
    if value:
        from . import __version__

        typer.echo(f"earsie {__version__}")
        raise typer.Exit()


_selected: str | None = None  # --workspace, for the command being run


@app.callback()
def _main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Print the version."),
    ] = False,
    workspace_: Annotated[
        str | None,
        typer.Option(
            "--workspace",
            "-w",
            metavar="NAME",
            help="Use this user workspace, wherever you are (or set EARSIE_WORKSPACE).",
        ),
    ] = None,
) -> None:
    """A workspace holds earsie.toml, the requirements and their data. It is
    your user's by default, outside your repositories; 'earsie init --scope
    project' keeps one in a repository's .earsie/ to share it with a team."""


def _load(migrating: bool = False) -> config.Config:
    try:
        cfg = config.load_location(workspace.resolve(selected=_selected))
    except config.ConfigError as e:
        raise _fail(str(e), CONFIG) from e
    if not migrating and (why := config.interrupted_move(cfg)):
        raise _fail(why, CONFIG)  # not a silent pass over no requirements
    return cfg


def _inside(cfg: config.Config, path: Path) -> bool:
    return path.resolve().is_relative_to(cfg.root.resolve())


def _in_workspace(cfg: config.Config, given: str | Path) -> Path:
    """A file named in a command: as given when it is in the workspace from
    here, otherwise relative to the workspace's root, as earsie prints paths.
    A repository's own requirements/ is not the workspace's."""
    path = Path(given).expanduser()
    if path.is_absolute() or (path.exists() and _inside(cfg, path)):
        return path
    return cfg.root / path


# ---------------------------------------------------------------- init

SKILL_PATH = ".claude/skills/earsie/SKILL.md"


def _parse_component(spec: str) -> config.Component:
    parts = [p.strip() for p in spec.split(":", 2)]
    if len(parts) != 3 or not all(parts):
        raise _fail(f"--component must be 'folder:PREFIX:subject phrase', got '{spec}'")
    folder, prefix, subject = parts
    if not config.FOLDER_RE.match(folder):
        raise _fail(f"component folder '{folder}' must be lower-case letters, digits and hyphens")
    if not config.PREFIX_RE.match(prefix):
        raise _fail(f"component prefix '{prefix}' must be upper-case letters and digits")
    return config.Component(folder, prefix, (" ".join(subject.split()),))


def _install_skill(root: Path, force: bool = False) -> str:
    """Copy the Claude Code skill shipped with earsie into a requirements repo."""
    from .services import install as inst

    r = inst.install(inst.project_dir(root), force=force)
    where = r.path.relative_to(root)
    if r.action == inst.REFUSED:
        typer.echo(f"Left {where} as it is: {r.detail}", err=True)
        raise typer.Exit(1)
    return {inst.UNCHANGED: f"{where} is up to date"}.get(r.action, f"Updated {where}")


@app.command()
def init(
    path: Annotated[
        Path,
        typer.Argument(
            help="The directory that uses the workspace (user scope) or keeps it "
            "in its .earsie/ (project scope)."
        ),
    ] = Path("."),
    scope: Annotated[
        str,
        typer.Option(
            help="'user': kept in your user's data directory, outside the repository "
            "(the default). 'project': kept in the repository's .earsie/."
        ),
    ] = "user",
    workspace_name: Annotated[
        str | None,
        typer.Option(help="Name of a user workspace. Default: from the product name."),
    ] = None,
    name: Annotated[str | None, typer.Option(help="Product name.")] = None,
    sources_dir: Annotated[
        str | None,
        typer.Option(
            help="Where issue snapshots are stored, relative to the workspace or "
            "absolute. Default: sources/ in the workspace."
        ),
    ] = None,
    component: Annotated[
        list[str] | None,
        typer.Option(help="'folder:PREFIX:subject phrase'. Repeat for several components."),
    ] = None,
    update_skill: Annotated[
        bool,
        typer.Option(
            help="In a project workspace, only refresh its copy of the Claude Code skill."
        ),
    ] = False,
    skill: Annotated[
        bool,
        typer.Option(
            "--skill",
            help="Project scope: also put the Claude Code skill in the repository "
            "(see 'earsie install').",
        ),
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="With --update-skill: replace a copy you have edited.")
    ] = False,
) -> None:
    """Create a workspace: earsie.toml and the requirements/ layout.

    By default it is your user's: nothing is written to the repository, which
    is bound to the workspace in your settings. With --scope project it is
    kept in the repository's .earsie/, to commit and share.
    """
    folder = path.expanduser().resolve()
    if update_skill:
        if workspace.project_at(folder) is None:
            raise _fail(
                f"no project workspace in {folder}; the skill for user workspaces is "
                "installed with 'earsie install'", NOT_FOUND,
            )  # fmt: skip
        typer.echo(_install_skill(folder, force=force))
        return
    if scope not in ("user", "project"):
        raise _fail("--scope must be 'user' or 'project'")

    found = workspace.find_project(folder)
    if scope == "project":
        if workspace.project_at(folder) is not None:
            raise _fail(f"{folder} already has a project workspace")
        root = folder / workspace.PROJECT_DIR
    else:
        if skill:
            raise _fail("a user workspace keeps nothing in the repository; install the skill "
                        "for your user with 'earsie install'")  # fmt: skip
        if found is not None:
            raise _fail(
                f"{folder} is in the project workspace kept in {found[0]}, which earsie uses "
                "there before any user workspace; use that one, or run this elsewhere"
            )
        if not folder.is_dir():
            raise _fail(f"{folder} is not a directory", NOT_FOUND)
        if (bound := workspace.bindings().get(folder)) is not None:
            raise _fail(
                f"{folder} is already bound to workspace '{bound}'; run 'earsie workspace "
                "unbind' first to use a new one here"
            )

    name = name or typer.prompt("Product name", default=folder.name)
    if scope == "user":
        try:
            ws = workspace.check_name(workspace_name or workspace.slug(name))
        except ValueError as e:
            raise _fail(f"{e}; choose one with --workspace-name") from e
        root = workspace.user_root(ws)
        if root.exists():
            raise _fail(
                f"workspace '{ws}' already exists in {root}; use it here with "
                f"'earsie workspace bind {ws}', or choose another --workspace-name"
            )
    sources_dir = sources_dir or typer.prompt(
        "Snapshot storage (relative to the workspace, or absolute)", default="sources"
    )
    if component:
        components = [_parse_component(c) for c in component]
    else:
        folder_name = typer.prompt("First component folder (e.g. platform)")
        prefix = typer.prompt(
            "ID prefix", default=re.sub(r"[^A-Z0-9]", "", folder_name.upper())[:4]
        )
        subject = typer.prompt("Subject phrase", default=f"the {folder_name.replace('-', ' ')}")
        components = [_parse_component(f"{folder_name}:{prefix}:{subject}")]

    root.mkdir(parents=True, exist_ok=True)
    write_text_atomic(root / config.CONFIG_NAME, config.render(name, sources_dir, components))
    for c in components:
        (root / config.REQUIREMENTS_DIR / c.folder).mkdir(parents=True, exist_ok=True)
    if scope == "project":
        from .services.migrate import GITIGNORE

        if not (root / ".gitignore").exists():
            write_text_atomic(root / ".gitignore", GITIGNORE)
        typer.echo(f"Created a project workspace in {root}  (commit it to share it)")
    else:
        workspace.bind(folder, ws)
        typer.echo(f"Created workspace '{ws}' in {root}")
        typer.echo(f"Bound {folder} to it; nothing was written there")
    if skill:
        _install_skill(folder)
        typer.echo(f"Created {SKILL_PATH}  (Claude Code skill)")
    for c in components:
        typer.echo(
            f"Created {config.REQUIREMENTS_DIR}/{c.folder}/  ({c.prefix}, '{c.subjects[0]}')"
        )
    if not skill:
        typer.echo("Run 'earsie install' once to make the Claude Code skill available.")


# ---------------------------------------------------------------- install / doctor


@app.command()
def install(
    project: Annotated[
        Path | None,
        typer.Option(help="Install into this project's .claude/skills/ instead of your user's."),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Replace a skill file you have edited.")
    ] = False,
) -> None:
    """Install or update the Claude Code skill. Safe to run again at any time."""
    from .services import install as inst

    folder = inst.project_dir(project.resolve()) if project else inst.user_dir()
    r = inst.install(folder, force=force)
    text = {
        inst.INSTALLED: f"Installed the earsie skill {r.detail} at {r.path}",
        inst.UPDATED: f"Updated the earsie skill at {r.path} ({r.detail})",
        inst.UNCHANGED: f"The earsie skill at {r.path} is up to date ({r.detail})",
        inst.REFUSED: f"Left {r.path} as it is: {r.detail}",
    }[r.action]
    typer.echo(text, err=r.action == inst.REFUSED)
    if r.action == inst.REFUSED:
        raise typer.Exit(1)


@app.command()
def doctor(
    online: Annotated[
        bool, typer.Option("--online", help="Also check the credentials with each tracker.")
    ] = False,
    as_json: _Json = False,
) -> None:
    """Check the installation, the requirements repo and the tracker credentials."""
    from .services import doctor as doc

    checks = doc.run(online=online, selected=_selected)
    code = 1 if any(c.status == doc.FAIL for c in checks) else 0
    if as_json:
        raise _emit({"checks": [c.__dict__ for c in checks]}, code)
    width = max(len(c.name) for c in checks)
    for c in checks:
        typer.echo(f"{c.status:<4}  {c.name:<{width}}  {c.detail}")
    raise typer.Exit(code)


# ---------------------------------------------------------------- check


def _finding_line(f: Finding) -> str:
    note = "  (low confidence)" if f.confidence == "low" else ""
    return f"  {f.severity:<7}  {f.rule:<20} {f.message}{note}"


def _print_report(report: Report) -> None:
    for p in report.problems:
        typer.echo(f"{p.file.relative_to(report.root)}:{p.line}")
        typer.echo(_finding_line(p.finding))
    for t in report.tickets:
        if t.findings:
            typer.echo(f"ticket {t.id}  [{t.policy}]  {t.title}")
            for f in t.findings:
                typer.echo(_finding_line(f))
    for s in report.scenarios:
        if s.findings:
            typer.echo(f"{s.file}:{s.line}  Scenario: {s.name}")
            for f in s.findings:
                typer.echo(_finding_line(f))
    for r in report.results:
        if not r.findings:
            continue
        where = f"{r.file}:{r.line}  {r.id}" if r.file else "(text)"
        typer.echo(f"{where}  [{r.pattern or 'not EARS'}]")
        for f in r.findings:
            typer.echo(_finding_line(f))
    n = len(report.results)
    k = len(report.scenarios)
    scenarios = f", {k} scenario{'s' if k != 1 else ''}" if k else ""
    typer.echo(
        f"{n} requirement{'s' if n != 1 else ''}{scenarios} checked: "
        f"{report.errors} error{'s' if report.errors != 1 else ''}, "
        f"{report.warnings} warning{'s' if report.warnings != 1 else ''}"
    )


@app.command()
def check(
    targets: Annotated[
        list[str] | None,
        typer.Argument(
            metavar="[PATH_OR_ID]...",
            help="Files or folders, or requirement IDs and ticket keys. Default: everything.",
        ),
    ] = None,
    text: Annotated[str | None, typer.Option(help="Check one sentence instead of files.")] = None,
    as_json: _Json = False,
) -> None:
    """Check requirements and scenarios against EARS, Gherkin and the quality rules.

    A requirement ID checks that requirement and its scenarios; a ticket key
    checks the requirements derived from it, their scenarios and the ticket's
    policy. Exits with 1 if any error is found; warnings do not change it.
    """
    from .services.check import check_ids

    cfg = _load()
    targets = targets or []
    if text is not None:
        if targets:
            raise _fail("--text cannot be combined with paths or IDs")
        parsed, findings = check_sentence(text, cfg)
        result = Result(None, None, None, parsed.text, None, parsed.pattern, findings)
        report = Report(results=[result], root=cfg.root)
    else:
        is_path = {t: _in_workspace(cfg, t).exists() for t in targets}
        paths = [_in_workspace(cfg, t) for t in targets if is_path[t]]
        for path in paths:
            if not _inside(cfg, path):  # checking it would find nothing, and pass
                raise _fail(f"{path} is outside the workspace ({cfg.root})", NOT_FOUND)
        ids = [t.strip().upper() for t in targets if not is_path[t]]  # eng-12 is ENG-12
        for ident, given in zip(ids, [t for t in targets if not is_path[t]], strict=True):
            if not store.ID_RE.match(ident):
                raise _fail(f"{given} does not exist", NOT_FOUND)
        if paths and ids:
            raise _fail("give paths or IDs, not both")
        report = check_ids(cfg, ids) if ids else check_repo(cfg, paths)

    if as_json:
        raise _emit(report.to_dict(), 1 if report.errors else 0)
    _print_report(report)
    raise typer.Exit(1 if report.errors else 0)


# ---------------------------------------------------------------- assess


def _issue_line(i) -> str:
    note = "  (potential)" if i.kind == "potential" else ""
    if i.suppressed_by:
        note += f"  (not counted: {i.suppressed_by})"
    return f"  {i.severity:<8}  {i.rule:<20} '{_short(i.evidence)}'  {i.message}{note}"


def _short(text: str, limit: int = 60) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _dimension_line(dimensions) -> str:
    parts = []
    for d in dimensions:
        if d.score is None:
            parts.append(f"{d.name} n/a ({d.reason})")
        else:
            parts.append(f"{d.name} {d.score}" + ("" if d.weight else " (weight 0)"))
    return "  " + "  ".join(parts)


def _ears_line(ears: dict) -> str:
    if ears["compliant"] is None:
        return "  EARS: not assessed"
    pattern = f" [{ears['pattern']}]" if ears["pattern"] else ""
    rules = sorted({f["rule"] for f in ears["findings"]})
    found = f"  ({', '.join(rules)})" if rules else ""
    return f"  EARS: {'compliant' if ears['compliant'] else 'not compliant'}{pattern}{found}"


def _score_text(a) -> str:
    from .core.quality import tenths

    return "-" if a.score is None else f"{tenths(a.score):.1f}"


def _print_assessed(r) -> None:
    a = r.assessment
    where = f"  {r.file}:{r.line}" if r.file else ""
    typer.echo(f"{r.id or '(text)'}  {a.status}  {_score_text(a)}{where}")
    if a.reason:
        typer.echo(f"  ({a.reason})")
    typer.echo(_dimension_line(a.dimensions))
    for i in a.issues:
        typer.echo(_issue_line(i))
    typer.echo(_ears_line(r.ears))


@app.command()
def assess(
    targets: Annotated[
        list[str] | None,
        typer.Argument(
            metavar="[ID]...",
            help="Requirement IDs or ticket keys. Default: every requirement not deprecated.",
        ),
    ] = None,
    text: Annotated[
        str | None, typer.Option(help="Assess one requirement given as text instead.")
    ] = None,
    as_json: _Json = False,
) -> None:
    """Measure requirement quality in six dimensions, with EARS compliance shown apart.

    The score is a heuristic (see the README): every point lost is traced to a
    rule and the text it matched. A ticket key assesses the requirements
    derived from it. Exits with 1 if any requirement fails; that is a result,
    not an error.
    """
    from . import __version__
    from .core.quality import FAIL, RULESET_VERSION
    from .services import quality as svc

    cfg = _load()
    if text is not None:
        if targets:
            raise _fail("--text cannot be combined with IDs")
        if not text.strip():
            raise _fail("--text is empty; give the requirement to assess")
        rows = [svc.assess_text(cfg, text)]
    else:
        rows = svc.assess_ids(cfg, targets or [])
    code = 1 if any(r.assessment.status == FAIL for r in rows) else 0
    summary = svc.summary(rows)
    if as_json:
        raise _emit(
            {
                "evaluator_version": __version__,
                "ruleset_version": RULESET_VERSION,
                "scoring": svc.scoring_of(cfg),
                "summary": summary,
                "requirements": [r.to_dict() for r in rows],
            },
            code,
        )
    for r in rows:
        _print_assessed(r)
    n, k = summary["assessed"], summary["critical"]
    typer.echo(
        f"{n} requirement{'s' if n != 1 else ''} assessed: {summary['pass']} pass, "
        f"{summary['fail']} fail, {summary['not_assessed']} not assessed; "
        f"{k} critical issue{'s' if k != 1 else ''}"
    )
    raise typer.Exit(code)


# ---------------------------------------------------------------- compare


def _num(value) -> str:
    return "n/a" if value is None else str(value)


def _signed(value) -> str:
    return "" if value is None else f"{value:+}"


def _print_comparison(out: dict) -> None:
    rel = out["relationship"]
    original = rel["original"]["id"] or "the original text"
    ids = ", ".join(t["id"] for t in rel["transformed"])
    typer.echo(f"{original} -> {ids}  ({rel['type']})")
    score = out["score"]
    before, after = _num(score["before"]), _num(score["after"])
    typer.echo(f"Score  {before} -> {after}  {_signed(score['delta'])}  {out['verdict']}")
    typer.echo(f"  {'dimension':<18} {'before':>6} {'after':>6} {'delta':>6}")
    excluded = {d["name"]: d["reason"] for d in out["excluded_dimensions"]}
    for d in out["dimensions"]:
        note = f"  (not compared: {excluded[d['name']]})" if d["name"] in excluded else ""
        typer.echo(f"  {d['name']:<18} {_num(d['before']):>6} {_num(d['after']):>6} "
                   f"{_signed(d['delta']):>6}{note}")  # fmt: skip
    for title, items in out["issues"].items():
        if items:
            typer.echo(f"{title.capitalize()} ({len(items)})")
            for i in items:
                where = f"  ({', '.join(i['members'])})" if i["members"] else ""
                kind = "  (potential)" if i["kind"] == "potential" else ""
                typer.echo(f"  {i['severity']:<8}  {i['rule']:<20} '{_short(i['evidence'])}'"
                           f"{where}{kind}")  # fmt: skip
    ears = out["ears"]
    before_ears = {True: "compliant", False: "not compliant", None: "not assessed"}
    typer.echo(f"EARS: before {before_ears[ears['before']['compliant']]}; after "
               f"{ears['after']['compliant_count']} of {ears['after']['total']} "
               "compliant")  # fmt: skip
    structural = out["structural"]
    for title, items in (("Information loss", structural["information_loss"]),
                         ("Added in the rewrite", structural["additions"])):  # fmt: skip
        if items:
            typer.echo(f"{title} (structural; check by hand)")
            for w in items:
                note = "  (low confidence)" if w["confidence"] == "low" else ""
                typer.echo(f"  {w['rule']:<20} '{_short(w['evidence'])}'  {w['message']}{note}")
    typer.echo("Semantic equivalence: not assessed (human review)")


@app.command()
def compare(
    ticket: Annotated[
        str | None,
        typer.Argument(
            metavar="[TICKET]",
            help="A stored ticket: its description is the original, and the requirements "
            "derived from it the rewrite.",
        ),
    ] = None,
    original: Annotated[
        str | None, typer.Option(help="The original requirement, as text, instead of a ticket.")
    ] = None,
    to: Annotated[
        list[str] | None,
        typer.Option("--to", metavar="ID", help="A rewritten requirement, by ID. Repeatable."),
    ] = None,
    to_text: Annotated[
        list[str] | None,
        typer.Option(
            "--to-text", metavar="TEXT", help="A rewritten requirement, as text. Repeatable."
        ),
    ] = None,
    as_json: _Json = False,
) -> None:
    """Compare an original requirement with what it was rewritten into.

    One rewritten requirement or several: each keeps its own assessment, and
    the set is scored with each distinct issue counted once. Reports resolved,
    remaining and introduced issues, EARS compliance, and numbers, names,
    negations and conditions the rewrite lost. Whether the meaning is the same
    is not assessed: that needs a person. Exits with 1 if the rewrite regressed.
    """
    from . import __version__
    from .core.compare import REGRESSED
    from .core.quality import RULESET_VERSION
    from .services import quality as svc

    if ticket is not None and original is not None:
        raise _fail("give a TICKET or --original, not both")
    if ticket is None and original is None:
        raise _fail("give a TICKET, or the original text with --original")
    if original is not None and not original.strip():
        raise _fail("--original is empty; give the original requirement")
    to = list(dict.fromkeys(t.strip().upper() for t in to or []))
    to_text = to_text or []
    if original is not None and not (to or to_text):
        raise _fail("with --original, name the rewritten requirements with --to or --to-text")
    if any(not t.strip() for t in to_text):
        raise _fail("--to-text is empty; give the rewritten requirement")
    cfg = _load()
    out = {
        "evaluator_version": __version__,
        "ruleset_version": RULESET_VERSION,
        **svc.compare(cfg, ticket, original, to, to_text),
    }
    code = 1 if out["verdict"] == REGRESSED else 0
    if as_json:
        raise _emit(out, code)
    for warning in out["warnings"]:
        typer.echo(f"warning: {warning}", err=True)
    _print_comparison(out)
    raise typer.Exit(code)


# ---------------------------------------------------------------- new

_TEMPLATES = {
    "ubiquitous": (),
    "event-driven": ("when",),
    "state-driven": ("while",),
    "optional-feature": ("where",),
    "unwanted-behaviour": ("if",),
    "complex": ORDER,
}
_SLOT_PROMPTS = {
    "where": "Where (feature that must be included)",
    "while": "While (state the system is in)",
    "when": "When (triggering event)",
    "if": "If (unwanted condition or event)",
}


def _clean(value: str, keyword: str) -> str:
    value = " ".join(value.split()).rstrip(".,; ")
    return re.sub(rf"^{keyword}\s+", "", value, flags=re.I)


def _choose(label: str, options: list[str], default: str | None = None) -> str:
    for i, option in enumerate(options, 1):
        typer.echo(f"  {i}. {option}")
    while True:
        answer = typer.prompt(label, default=default or options[0]).strip()
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1]
        if answer in options:
            return answer
        typer.echo(f"Choose 1-{len(options)} or type one of the options.")


def _feature_name(feature: str) -> str:
    feature = re.sub(r"[\s_]+", "-", feature.strip().lower()).removesuffix(".md")
    if not store.FEATURE_RE.match(feature):
        raise _fail(f"feature '{feature}' must be lower-case letters, digits and hyphens")
    if feature == "readme":
        raise _fail("'readme' is not a feature name: README.md files under requirements/ "
                    "describe the repo and are not read as requirements")  # fmt: skip
    return feature


@app.command()
def new(
    component: Annotated[
        str | None, typer.Option("--component", "-c", help="Component folder.")
    ] = None,
    feature: Annotated[
        str | None, typer.Option("--feature", "-f", help="Feature file name, without .md.")
    ] = None,
    subject: Annotated[str | None, typer.Option(help="Subject phrase before 'shall'.")] = None,
    where: Annotated[str | None, typer.Option(help="Optional-feature clause.")] = None,
    while_: Annotated[str | None, typer.Option("--while", help="State clause.")] = None,
    when: Annotated[str | None, typer.Option(help="Trigger clause.")] = None,
    if_: Annotated[str | None, typer.Option("--if", help="Unwanted-behaviour clause.")] = None,
    response: Annotated[str | None, typer.Option(help="What the subject shall do.")] = None,
    text: Annotated[
        str | None, typer.Option(help="A complete sentence, instead of the slot options.")
    ] = None,
    source: Annotated[
        str | None,
        typer.Option(help="Imported issue this requirement is derived from, e.g. ENG-123."),
    ] = None,
    dry_run: Annotated[bool, typer.Option(help="Show the sentence; write nothing.")] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Machine-readable output. Never asks anything.")
    ] = False,
) -> None:
    """Author a requirement from an EARS template and add it as a draft.

    With neither --response nor --text, the slots are asked interactively. The
    requirement is written only if it has no errors. With --source, the ID is
    derived from the issue (ENG-123.1) and the issue's content hash is recorded.
    """
    cfg = _load()
    snapshot = None
    if source is not None:
        try:
            source = ticket_service.resolve_key(cfg, source)
        except tickets.TicketError as e:
            raise _fail(str(e), e.code) from e
        snapshot = tickets.load(cfg, source)
        if snapshot is None:
            raise _fail(f"no snapshot for {source}; fetch or import the ticket first", NOT_FOUND)
    if not cfg.components:
        raise _fail("no components declared in earsie.toml", CONFIG)
    folders = [c.folder for c in cfg.components]
    if as_json:  # nothing may be asked: a prompt would land in the JSON
        missing = [
            flag
            for flag, absent in (
                ("--component", component is None and len(folders) > 1),
                ("--feature", feature is None),
                ("--text or --response", text is None and response is None),
            )
            if absent
        ]
        if missing:
            raise _fail(f"with --json, give {', '.join(missing)}")

    if component is None:
        component = folders[0] if len(folders) == 1 else _choose("Component", folders)
    comp = cfg.component(component)
    if comp is None:
        raise _fail(f"unknown component '{component}'; declared: {', '.join(folders)}")

    feature = feature or typer.prompt("Feature (file name, e.g. login)")
    feature = _feature_name(feature)

    slots = {"where": where, "while": while_, "when": when, "if": if_}
    if text is not None:
        if response is not None or any(slots.values()) or subject is not None:
            raise _fail("--text cannot be combined with the slot options")
        sentence = " ".join(text.split())
    else:
        sentence = _from_slots(cfg, comp, slots, subject, response)
    parsed, findings = check_sentence(sentence, cfg, comp.folder)
    errors = any(f.severity == ERROR for f in findings)

    req_id = path = source_line = None
    if not errors and not dry_run:
        if snapshot is not None:
            req_id = store.next_id(cfg, snapshot.identifier, derived=True)
            source_line = f"{snapshot.identifier} @ {snapshot.short_hash}"
        else:
            req_id = store.next_id(cfg, comp.prefix)
        path = store.append_entry(cfg, comp.folder, feature, req_id, sentence, source=source_line)

    if as_json:
        out = {
            "written": path is not None,
            "id": req_id,
            "file": str(path.relative_to(cfg.root)) if path else None,
            "text": sentence,
            "pattern": parsed.pattern,
            "status": "draft" if path else None,
            "source": source_line,
            "valid": not errors,
            "findings": [f.to_dict() for f in findings],
        }
        raise _emit(out, 1 if errors else 0)
    typer.echo(sentence)
    typer.echo(f"  pattern: {parsed.pattern or 'not EARS'}")
    for f in findings:
        typer.echo(_finding_line(f))
    if errors:
        typer.echo("Not written: fix the errors above.", err=True)
        raise typer.Exit(1)
    if path is not None:
        typer.echo(f"Added {req_id} (draft) to {path.relative_to(cfg.root)}")


def _from_slots(
    cfg: config.Config,
    comp: config.Component,
    slots: dict[str, str | None],
    subject: str | None,
    response: str | None,
) -> str:
    if response is None:
        pattern = _choose("Pattern", list(_TEMPLATES))
        optional = pattern == "complex"
        for keyword in _TEMPLATES[pattern]:
            if slots[keyword] is None:
                label = _SLOT_PROMPTS[keyword] + (" (blank to skip)" if optional else "")
                slots[keyword] = typer.prompt(label, default="" if optional else None)
        allowed = list(dict.fromkeys((*comp.subjects, *cfg.product_subjects)))
        if subject is None:
            subject = allowed[0] if len(allowed) == 1 else _choose("Subject", allowed)
        response = typer.prompt(f"{subject} shall")
    subject = subject or comp.subjects[0]
    clauses = [(k, _clean(v, k)) for k, v in slots.items() if v and v.strip()]
    return build(" ".join(subject.split()), _clean(response, "shall"), clauses)


# ---------------------------------------------------------------- edit


@app.command()
def edit(
    req_id: Annotated[str, typer.Argument(metavar="ID", help="The requirement to change.")],
    text: Annotated[str, typer.Option(help="The new sentence, complete.")],
    as_json: _Json = False,
) -> None:
    """Replace a requirement's sentence. The ID, source and notes are kept.

    Written only if the sentence has no errors. An approved requirement goes
    back to draft, to be approved again. A deprecated one is not changed.
    """
    cfg = _load()
    e = reqs.edit(cfg, req_id, text)
    code = 1 if e.problem else 0
    if as_json:
        out = {
            "id": e.id,
            "file": e.file,
            "written": e.written,
            "before": e.before,
            "text": e.text,
            "pattern": e.pattern,
            "status_before": e.status_before,
            "status": e.status,
            "valid": not any(f.severity == ERROR for f in e.findings),
            "findings": [f.to_dict() for f in e.findings],
        }
        if e.problem:
            out["problem"] = e.problem
        raise _emit(out, code)
    typer.echo(e.text)
    typer.echo(f"  pattern: {e.pattern or 'not EARS'}")
    for f in e.findings:
        typer.echo(_finding_line(f))
    if e.problem:
        typer.echo(f"{e.id}: {e.problem}", err=True)
        raise typer.Exit(code)
    if not e.written:
        typer.echo(f"{e.id} already says this; nothing written.")
        return
    back = " (approved -> draft: approve it again)" if e.status != e.status_before else ""
    typer.echo(f"Updated {e.id} in {e.file}{back}")


# ---------------------------------------------------------------- import


@app.command("import")
def import_(
    file: Annotated[
        Path | None,
        typer.Argument(help="JSON file with one issue or a list. Omit or '-' for standard input."),
    ] = None,
    as_json: _Json = False,
) -> None:
    """Store snapshots of tracker issues, and flag requirements whose issue changed.

    Each issue needs an identifier (ENG-123), a title and its description field
    (empty is fine, missing is not); state, labels, url, updatedAt, parent and
    children are kept when present. Issues read through an MCP server work the
    same way. Nothing is validated as a requirement, and no requirement is edited.
    """
    cfg = _load()
    try:
        raw = sys.stdin.read() if file is None or str(file) == "-" else file.read_text("utf-8")
        items = [tickets.normalize(r, whole=True) for r in tickets.parse_payload(raw)]
        for t in items:
            t.provider = tickets.provider_for(cfg, t.identifier)
        stored = ticket_service.store_all(cfg, items)
    except tickets.TicketError as e:
        raise _fail(str(e), e.code) from e
    except OSError as e:
        raise _fail(str(e), NOT_FOUND) from e
    _print_stored(cfg, stored, as_json)


def _print_stored(
    cfg: config.Config, results: list[ticket_service.Stored], as_json: bool = False
) -> None:
    if as_json:
        rows = [
            {
                "id": r.ticket.identifier,
                "provider": r.ticket.provider,
                "title": r.ticket.title,
                "outcome": r.outcome,
                "source_changed": r.stale,
                "diff": r.diff,
                "policy_changed": (
                    {"from": r.policy_changed[0], "to": r.policy_changed[1]}
                    if r.policy_changed
                    else None
                ),
            }
            for r in results
        ]
        raise _emit({"tickets": rows})
    for r in results:
        typer.echo(f"{r.ticket.identifier}  {r.outcome:<9}  {r.ticket.title}")
        if r.policy_changed:
            typer.echo(f"  policy changed: {r.policy_changed[0]} -> {r.policy_changed[1]}")
        if r.stale:
            typer.echo(f"  source changed, review needed: {', '.join(r.stale)}")
            if r.diff:
                typer.echo(_indent(r.diff, 4))
    n = len(results)
    where = sorted({str(tickets.directory(cfg, r.ticket.provider)) for r in results})
    typer.echo(f"{n} issue{'s' if n != 1 else ''} stored in {', '.join(where) or '-'}")


@app.command()
def fetch(
    refs: Annotated[
        list[str],
        typer.Argument(metavar="TICKET...", help="ENG-123, BGH-7 or owner/repo#7."),
    ],
    children: Annotated[
        bool, typer.Option("--children", help="Also fetch sub-tickets, recursively.")
    ] = False,
    as_json: _Json = False,
) -> None:
    """Read tickets from Linear or GitHub and store them, as `import` does.

    Linear needs LINEAR_API_KEY; GitHub needs GITHUB_TOKEN, GH_TOKEN or a
    signed-in `gh`. Only reads; nothing in the tracker is changed.
    """
    cfg = _load()
    try:
        stored = ticket_service.fetch(cfg, refs, children=children)
    except tickets.TicketError as e:
        raise _fail(str(e), e.code) from e
    except ProviderError as e:
        raise _provider_fail(e) from e
    _print_stored(cfg, stored, as_json)


def _indent(text: str, by: int) -> str:
    return "\n".join(" " * by + line for line in text.splitlines())


# ---------------------------------------------------------------- trace


_STATE_TEXT = {
    tickets.CURRENT: "source unchanged",
    tickets.CHANGED: "SOURCE CHANGED, review needed",
    tickets.MISSING: "snapshot not found",
    None: "no source issue",
}


@app.command()
def trace(
    ident: Annotated[str, typer.Argument(metavar="ID", help="A requirement ID or an issue ID.")],
    reviewed: Annotated[
        bool,
        typer.Option(
            "--reviewed",
            help="After reviewing a changed issue, record its current content as the baseline.",
        ),
    ] = False,
    as_json: _Json = False,
) -> None:
    """Show the link between requirements and their source ticket, and any drift."""
    cfg = _load()
    try:
        t = reqs.trace(cfg, ident, reviewed=reviewed)
    except reqs.NotFoundError as e:
        raise _fail(str(e), NOT_FOUND) from e
    snap, issue, links, marked = t.ticket, t.key, t.links, t.marked

    if as_json:
        issue_data = None
        if issue:
            issue_data = {"identifier": issue, "snapshot": snap is not None}
            if snap:
                issue_data |= {
                    "title": snap.title,
                    "state": snap.state,
                    "url": snap.url,
                    "fetched_at": snap.fetched_at,
                    "hash": snap.short_hash,
                    "parent": snap.parent,
                    "children": snap.children,
                }
        raise _emit({"issue": issue_data, "requirements": links, "reviewed": marked})

    if snap:
        state = f"  [{snap.state}]" if snap.state else ""
        typer.echo(f"{snap.identifier}  {snap.title}{state}")
        if snap.url:
            typer.echo(f"  {snap.url}")
        typer.echo(f"  snapshot {snap.short_hash}, fetched {snap.fetched_at}")
    elif issue:
        typer.echo(f"{issue}  snapshot not found; re-import {issue} to compare")
    if issue and not links:
        typer.echo("  no requirements are derived from this issue")
    for row in links:
        typer.echo(
            f"{row['id']}  {row['status'] or 'no status'}  {row['file']}:{row['line']}  "
            f"{_STATE_TEXT[row['source_state']]}"
        )
        typer.echo(f"  {row['text']}")
        for sc in row.get("scenarios", []):
            draft = "  (draft)" if sc["draft"] else ""
            typer.echo(f"  scenario  {sc['name']}  {sc['file']}:{sc['line']}{draft}")
        if row["diff"]:
            typer.echo(_indent(row["diff"], 4))
        elif row["source_state"] == tickets.CHANGED:
            typer.echo("    The earlier snapshot is not available, so the change cannot be shown.")
    for req_id in marked:
        typer.echo(f"Marked {req_id} as reviewed against {snap.identifier} @ {snap.short_hash}")
    if reviewed and not marked:
        typer.echo("Nothing to mark: no requirement here has a changed source.")


# ---------------------------------------------------------------- list


@app.command("list")
def list_(
    by: Annotated[str, typer.Option(help=f"Group by: {', '.join(reqs.VIEWS)}.")] = "component",
    status: Annotated[str | None, typer.Option(help="Only this status.")] = None,
    component: Annotated[
        str | None, typer.Option("--component", "-c", help="Only this component folder.")
    ] = None,
    as_json: _Json = False,
) -> None:
    """List requirements grouped by component, feature, pattern, status or source issue."""
    cfg = _load()
    if by not in reqs.VIEWS:
        raise _fail(f"--by must be one of: {', '.join(reqs.VIEWS)}")
    groups = reqs.grouped(cfg, by, status, component)

    if as_json:
        out = [{"name": name, "requirements": rows} for name, rows in groups.items()]
        raise _emit({"by": by, "groups": out})
    if not groups:
        typer.echo("No requirements.")
    for name, rows in groups.items():
        typer.echo(f"{name} ({len(rows)})")
        width = max(len(r["id"]) for r in rows)
        for r in rows:
            flag = "  [source changed]" if r["source_state"] == tickets.CHANGED else ""
            typer.echo(
                f"  {r['id']:<{width}}  {r['status'] or '-':<10}  "
                f"{r['pattern'] or 'not EARS':<18}  {r['text']}{flag}"
            )


# ---------------------------------------------------------------- approve / deprecate


def _status_rows(cfg: config.Config, ids: list[str], status: str) -> list[dict]:
    rows = []
    for c in reqs.set_status(cfg, ids, status):
        row: dict = {"id": c.id, "before": c.before, "status": None if c.problem else status}
        if c.problem:
            row |= {"problem": c.problem, "errors": [f.to_dict() for f in c.errors]}
        rows.append(row)
    return rows


def _print_status_rows(rows: list[dict]) -> None:
    for row in rows:
        if "problem" in row:
            typer.echo(f"{row['id']}: {row['problem']}", err=True)
            for f in row["errors"]:
                typer.echo(f"  {f['severity']:<7}  {f['rule']:<20} {f['message']}", err=True)
        else:
            typer.echo(f"{row['id']}: {row['before'] or 'no status'} -> {row['status']}")


@app.command()
def approve(
    ids: Annotated[list[str], typer.Argument(metavar="ID_OR_FEATURE_FILE...")],
    scenario: Annotated[
        list[str] | None,
        typer.Option(help="With a .feature file: only this scenario. Repeat for several."),
    ] = None,
    as_json: _Json = False,
) -> None:
    """Approve requirements, or the draft scenarios of a .feature file.

    Refused for anything that has errors. Approving a scenario removes its
    @draft tag.
    """
    feature_files = [i for i in ids if i.endswith(".feature")]
    req_ids = [i for i in ids if not i.endswith(".feature")]
    if scenario and not feature_files:
        raise _fail("--scenario needs a .feature file")
    cfg = _load()
    files = []
    if feature_files:
        from .services import scenarios

        for path in feature_files:
            result = scenarios.approve(cfg, _in_workspace(cfg, path), scenario)
            files.append({"file": path, "approved": result.approved, "problems": result.problems})
    rows = _status_rows(cfg, req_ids, "approved") if req_ids else []
    failed = any(f["problems"] for f in files) or any("problem" in r for r in rows)
    if as_json:
        raise _emit({"requirements": rows, "feature_files": files}, 1 if failed else 0)
    for f in files:
        for name in f["approved"]:
            typer.echo(f"{f['file']}: '{name}' draft -> approved")
        for problem in f["problems"]:
            typer.echo(f"{f['file']}: {problem}", err=True)
        if not f["approved"] and not f["problems"]:
            typer.echo(f"{f['file']}: no draft scenarios")
    _print_status_rows(rows)
    if failed:
        raise typer.Exit(1)


@app.command()
def deprecate(
    ids: Annotated[list[str], typer.Argument(metavar="ID...")],
    as_json: _Json = False,
) -> None:
    """Mark requirements as deprecated."""
    rows = _status_rows(_load(), ids, "deprecated")
    failed = any("problem" in r for r in rows)
    if as_json:
        raise _emit({"requirements": rows}, 1 if failed else 0)
    _print_status_rows(rows)
    if failed:
        raise typer.Exit(1)


# ---------------------------------------------------------------- move / add-component


@app.command()
def move(
    ids: Annotated[list[str], typer.Argument(metavar="ID...")],
    component: Annotated[str, typer.Option("--component", "-c", help="Target component folder.")],
    feature: Annotated[str, typer.Option("--feature", "-f", help="Target feature file name.")],
    as_json: _Json = False,
) -> None:
    """Move requirements to another feature file. IDs, metadata and notes are kept."""
    cfg = _load()
    if cfg.component(component) is None:
        folders = ", ".join(c.folder for c in cfg.components)
        raise _fail(f"unknown component '{component}'; declared: {folders}")
    feature = _feature_name(feature)
    from .services import scenarios as scenario_service

    rows = []
    for req_id in (i.strip().upper() for i in ids):
        matches = [e for e in store.load_all(cfg)[0] if e.id == req_id]
        if len(matches) != 1:
            problem = "not found" if not matches else "used by more than one requirement"
            rows.append({"id": req_id, "problem": problem})
            continue
        origin = matches[0].file
        target = store.move_entry(cfg, matches[0], component, feature)
        rows.append(
            {
                "id": req_id,
                "from": str(origin.relative_to(cfg.root)),
                "to": str(target.relative_to(cfg.root)),
                "moved": target.resolve() != origin.resolve(),
                "scenarios": [],
                "scenarios_kept": [],
            }
        )
    # Then their scenarios: those testing only requirements moved together go too.
    moved_rows = [r for r in rows if r.get("moved")]
    every_moved = {r["id"] for r in moved_rows}
    for origin_md in dict.fromkeys(r["from"] for r in moved_rows):
        target_md = next(r["to"] for r in moved_rows if r["from"] == origin_md)
        result = scenario_service.move_with(
            cfg,
            (cfg.root / origin_md).with_suffix(".feature"),
            (cfg.root / target_md).with_suffix(".feature"),
            every_moved,
        )
        first = next(r for r in moved_rows if r["from"] == origin_md)
        first["scenarios"], first["scenarios_kept"] = result.names, result.kept
    failed = any("problem" in r for r in rows)
    if as_json:
        raise _emit({"requirements": rows}, 1 if failed else 0)
    for r in rows:
        if "problem" in r:
            typer.echo(f"{r['id']}: {r['problem']}", err=True)
        elif r["moved"]:
            typer.echo(f"{r['id']}: {r['from']} -> {r['to']}")
            for name in r["scenarios"]:
                typer.echo(f"  scenario '{name}' moved with it")
            for why in r["scenarios_kept"]:
                typer.echo(f"  scenario {why}")
        else:
            typer.echo(f"{r['id']}: already in {r['to']}")
    if failed:
        raise typer.Exit(1)


@app.command("add-component")
def add_component(
    spec: Annotated[str, typer.Argument(metavar="FOLDER:PREFIX:SUBJECT")],
    as_json: _Json = False,
) -> None:
    """Declare a new component in earsie.toml, e.g. "mobile-app:MOB:the mobile app"."""
    cfg = _load()
    comp = _parse_component(spec)
    team_keys = {
        m.group(1)
        for e in store.load_all(cfg)[0]
        if (m := store.ID_RE.match(e.id)) and m.group(3) is not None
    }
    if comp.prefix in team_keys:
        raise _fail(f"prefix '{comp.prefix}' is the team key of issues already used as sources")
    try:
        config.add_component(cfg.root, comp)
    except config.ConfigError as e:
        raise _fail(str(e), CONFIG) from e
    (cfg.requirements_dir / comp.folder).mkdir(parents=True, exist_ok=True)
    if as_json:
        raise _emit({"component": _component_dict(comp)})
    typer.echo(f"Added component {comp.folder} ({comp.prefix}, '{comp.subjects[0]}')")


def _component_dict(c: config.Component) -> dict:
    return {"folder": c.folder, "prefix": c.prefix, "subjects": list(c.subjects),
            "repos": list(c.repos)}  # fmt: skip


# ---------------------------------------------------------------- export


@app.command()
def export(
    issue: Annotated[str, typer.Argument(metavar="ISSUE", help="Issue ID, e.g. ENG-123.")],
    description: Annotated[
        bool,
        typer.Option(
            "--description",
            help="Print the whole issue description with the requirements section "
            "replaced or added, ready to save back to the tracker.",
        ),
    ] = False,
    as_json: _Json = False,
) -> None:
    """Print the approved requirements of an issue as Markdown for the tracker.

    earsie does not contact the tracker; `earsie publish` or whoever runs this
    saves the text there.
    """
    cfg = _load()
    try:
        issue = ticket_service.resolve_key(cfg, issue)
    except tickets.TicketError as e:
        raise _fail(str(e), e.code) from e
    ex = reqs.export(cfg, issue)
    for item in ex.changed:
        typer.echo(
            f"warning: {item} changed after it was approved and is left out; "
            f"have it reviewed and run 'earsie approve {reqs.approve_target(item)}'.",
            err=True,
        )
    if not ex.approved:
        hint = f" ({ex.drafts} still draft; approve them first)" if ex.drafts else ""
        raise _fail(f"no approved requirements are derived from {issue}{hint}", REFUSED)
    if description and ex.ticket is None:
        raise _fail(f"no snapshot for {issue}; fetch or import the ticket first", NOT_FOUND)
    if ex.stale:
        typer.echo(
            f"warning: the issue changed after these were written: {', '.join(ex.stale)}. "
            f"Review with 'earsie trace {issue}'.",
            err=True,
        )
    full = ex.description()
    if as_json:
        out = {
            "issue": issue,
            "requirements": [{"id": e.id, "text": e.text} for e in ex.approved],
            "section": ex.section,
            "description": full,
            "source_changed": ex.stale,
        }
        raise _emit(out)
    else:
        typer.echo(full if description else ex.section, nl=False)


# ---------------------------------------------------------------- publish


@app.command()
def publish(
    ref: Annotated[str, typer.Argument(metavar="TICKET", help="ENG-123, BGH-7 or LOC-3.")],
    yes: Annotated[
        bool, typer.Option("--yes", help="Write the change. Needs --plan from the preview.")
    ] = False,
    plan_digest: Annotated[
        str | None,
        typer.Option("--plan", help="The digest the preview printed: write only that change."),
    ] = None,
    allow_incomplete: Annotated[
        bool, typer.Option("--allow-incomplete", help="Publish even if the policy is not met.")
    ] = False,
    as_json: _Json = False,
) -> None:
    """Write the approved requirements (and scenarios) into the ticket's description.

    Without --yes, fetches the ticket, refuses if anything needs review, and
    shows the change with its digest. With --yes --plan <digest>, writes that
    change and nothing else: if the ticket or the requirements changed since,
    nothing is written. Only the managed sections change; when nothing is
    approved any more, they are removed.
    """
    from .services import publish as pub

    if yes and not plan_digest:
        raise _fail(
            "--yes needs --plan <digest>: run 'earsie publish' without --yes first, "
            "so what is written is what was reviewed"
        )
    cfg = _load()
    try:
        p = pub.plan(cfg, ref, allow_incomplete=allow_incomplete)
        written, warnings = None, []
        if yes and not p.blocked and not p.unchanged:
            if plan_digest != p.digest:
                raise _fail(
                    f"the change to {p.key} is not the one reviewed (plan {plan_digest}, "
                    f"now {p.digest}); run 'earsie publish {p.key}' to see it",
                    CONFLICT,
                )
            written, warnings = pub.apply(cfg, p)
    except tickets.TicketError as e:
        raise _fail(str(e), e.code) from e
    except ProviderError as e:
        raise _provider_fail(e) from e

    digest = None if p.blocked or p.unchanged else p.digest
    if as_json:
        out = {
            "ticket": p.key,
            "provider": p.provider,
            "requirements": p.requirements,
            "scenarios": p.scenarios,
            "removal": p.removal,
            "blocked": p.blocked,
            "unchanged": p.unchanged,
            "diff": p.diff,
            "plan": digest,
            "written": written is not None,
            "warnings": warnings,
        }
        raise _emit(out, 1 if p.blocked else 0)

    for reason in p.blocked:
        typer.echo(f"blocked: {reason}", err=True)
    if p.blocked:
        raise typer.Exit(1)
    if p.unchanged:
        typer.echo(f"{p.key} already shows these requirements; nothing to write.")
        return
    if p.removal:
        typer.echo(
            f"Nothing derived from {p.key} is approved: this removes the published sections."
        )
    typer.echo(p.diff)
    if written is None:
        typer.echo(f"plan {digest}")
        typer.echo(
            f"Nothing written. Run 'earsie publish {p.key} --yes --plan {digest}' "
            f"to update {p.provider}."
        )
        return
    typer.echo(f"Updated {p.key} in {p.provider}.")
    for w in warnings:
        typer.echo(f"warning: {w}", err=True)


# ---------------------------------------------------------------- status


def _need(need: str, have: str) -> str:
    return f"{need:<8} {have}" if need != "none" else "none"


@app.command()
def status(
    ref: Annotated[str, typer.Argument(metavar="TICKET", help="ENG-123, BGH-7 or LOC-3.")],
    tree: Annotated[bool, typer.Option("--tree", help="Include sub-tickets, recursively.")] = False,
    as_json: _Json = False,
) -> None:
    """Show a ticket's policy, why it applies, and what is still missing."""
    cfg = _load()
    try:
        rows = ticket_service.status(cfg, ticket_service.resolve_key(cfg, ref), tree=tree)
    except tickets.TicketError as e:
        raise _fail(str(e), e.code) from e

    if as_json:
        out = []
        for row in rows:
            item = {"id": row.key, "depth": row.depth, "stored": row.ticket is not None}
            if row.ticket and row.coverage:
                c = row.coverage
                item |= {
                    "title": row.ticket.title,
                    "provider": row.ticket.provider,
                    "parent": row.ticket.parent,
                    "children": row.ticket.children,
                    "policy": {
                        "name": c.policy.name,
                        "ears": c.policy.ears,
                        "gherkin": c.policy.gherkin,
                        "reason": c.reason,
                    },
                    "approved": c.approved,
                    "drafts": c.drafts,
                    "covered": c.covered,
                    "uncovered": c.uncovered,
                    "complete": c.complete,
                    "findings": [f.to_dict() for f in c.findings],
                }
            out.append(item)
        raise _emit({"tickets": out})

    for row in rows:
        pad = "  " * row.depth
        if row.ticket is None or row.coverage is None:
            typer.echo(f"{pad}{row.key}  not stored; fetch it to see its status")
            continue
        c, t = row.coverage, row.ticket
        verdict = "complete" if c.complete else "incomplete"
        typer.echo(f"{pad}{t.identifier}  {t.title}  [{verdict}]")
        typer.echo(f"{pad}  policy    {c.policy.name}  ({c.reason})")
        drafts = f", {len(c.drafts)} draft" if c.drafts else ""
        typer.echo(
            f"{pad}  EARS      {_need(c.policy.ears, f'{len(c.approved)} approved{drafts}')}"
        )
        if not c.approved:
            covered = "no approved requirements to cover"
        else:
            n = len(c.approved)
            covered = f"{len(c.covered)} of {n} approved requirement{'s' if n != 1 else ''} covered"
        typer.echo(f"{pad}  Gherkin   {_need(c.policy.gherkin, covered)}")
        for f in c.findings:
            typer.echo(f"{pad}  {f.severity}  {f.rule}  {f.message}")


# ---------------------------------------------------------------- scenarios

scenario_app = typer.Typer(
    help="Add and change Gherkin scenarios, always as drafts.", no_args_is_help=True
)
app.add_typer(scenario_app, name="scenario")

_TextOption = Annotated[
    str | None, typer.Option("--text", help="The scenarios, in Gherkin, as one argument.")
]
_InputOption = Annotated[
    Path | None, typer.Option("--input", help="Read the scenarios from a file; '-' is stdin.")
]


def _gherkin_text(text: str | None, source: Path | None) -> str:
    if (text is None) == (source is None):
        raise _fail("give the scenarios with --text or --input (not both)")
    if text is not None:
        return text
    if str(source) == "-":
        return sys.stdin.read()
    try:
        return source.read_text(encoding="utf-8")
    except OSError as e:
        raise _fail(str(e), NOT_FOUND) from e


def _print_written(w, as_json: bool, verb: str) -> None:
    code = 0 if w.valid else 1
    if as_json:
        out = {
            "written": w.written,
            "file": w.file,
            "created_file": w.created_file,
            "valid": w.valid,
            "scenarios": [s.to_dict() for s in w.scenarios],
            "problems": [{"line": line, **f.to_dict()} for line, f in w.problems],
        }
        if w.status_before is not None:
            out["status_before"] = w.status_before
        raise _emit(out, code)
    where = "" if w.written else "(text) "
    for line, f in w.problems:
        typer.echo(f"{where}line {line}", err=True)
        typer.echo(_finding_line(f), err=True)
    for s in w.scenarios:
        if s.findings:
            typer.echo(f"{where}line {s.line}  Scenario: {s.name}", err=not w.valid)
            for f in s.findings:
                typer.echo(_finding_line(f), err=not w.valid)
    if not w.valid:
        typer.echo("Nothing written: fix the errors above.", err=True)
        raise typer.Exit(code)
    if not w.written:
        typer.echo(f"{w.file} already has this scenario; nothing written.")
        return
    created = "  (new file)" if w.created_file else ""
    for s in w.scenarios:
        typer.echo(f"{verb} '{s.name}' (draft) at {w.file}:{s.line}{created}")
    if w.status_before == "approved":
        typer.echo("It was approved; approve it again once reviewed.")


@scenario_app.command("add")
def scenario_add(
    text: _TextOption = None,
    source: _InputOption = None,
    as_json: _Json = False,
) -> None:
    """Add scenarios to the .feature file beside the requirements they test.

    Give one or more Scenario or Scenario Outline blocks, each tagged with the
    IDs of the requirements it tests (@ENG-123.1). They are written as given,
    tagged @draft, and only if nothing has an error. The file is created,
    named after the requirements' file, if it does not exist.
    """
    from .services import scenarios

    cfg = _load()
    _print_written(scenarios.add(cfg, _gherkin_text(text, source)), as_json, "Added")


@scenario_app.command("edit")
def scenario_edit(
    file: Annotated[Path, typer.Argument(help="The .feature file.")],
    name: Annotated[str, typer.Argument(help="The name of the scenario to replace.")],
    text: _TextOption = None,
    source: _InputOption = None,
    as_json: _Json = False,
) -> None:
    """Replace one scenario with the one given. The rest of the file is kept.

    The new scenario is a draft: an approved one must be approved again.
    Written only if it has no errors.
    """
    from .services import scenarios

    cfg = _load()
    _print_written(
        scenarios.edit(cfg, _in_workspace(cfg, file), name, _gherkin_text(text, source)),
        as_json,
        "Replaced with",
    )


@scenario_app.command("remove")
def scenario_remove(
    file: Annotated[Path, typer.Argument(help="The .feature file.")],
    name: Annotated[str, typer.Argument(help="The name of the scenario to remove.")],
    as_json: _Json = False,
) -> None:
    """Remove one scenario, with its tags. The rest of the file is kept."""
    from .services import scenarios

    cfg = _load()
    try:
        r = scenarios.remove(cfg, _in_workspace(cfg, file), name)
    except scenarios.Refused as e:
        raise _fail(str(e), REFUSED) from e
    if as_json:
        raise _emit({"removed": True, "file": r.file, "name": r.name,
                     "status_before": r.status_before})  # fmt: skip
    typer.echo(f"Removed '{r.name}' ({r.status_before}) from {r.file}")


# ---------------------------------------------------------------- workspaces

workspace_app = typer.Typer(
    help="List your user workspaces and bind directories to them.", no_args_is_help=True
)
app.add_typer(workspace_app, name="workspace")


@workspace_app.command("list")
def workspace_list(as_json: _Json = False) -> None:
    """Your user workspaces, the directories bound to each, and the workspace used here."""
    try:
        here = config.load_location(workspace.resolve(selected=_selected))
        current = {"scope": here.scope, "workspace": here.workspace, "root": str(here.root),
                   "resolved_by": here.resolved_by}  # fmt: skip
    except config.ConfigError:
        current = None
    table = workspace.bindings()
    rows = [
        {
            "name": name,
            "root": str(workspace.user_root(name)),
            "bindings": [str(d) for d, n in sorted(table.items()) if n == name],
            "current": bool(current) and current["workspace"] == name,
        }
        for name in workspace.user_workspaces()
    ]
    if as_json:
        raise _emit({"workspaces": rows, "current": current})
    for r in rows:
        mark = "*" if r["current"] else " "
        typer.echo(f"{mark} {r['name']}  {r['root']}")
        for d in r["bindings"]:
            typer.echo(f"    bound: {d}")
    if current is None:
        typer.echo("No workspace is used here.")
    elif current["scope"] == "project":
        typer.echo(f"Here: the project workspace in {current['root']}")
    if not rows:
        typer.echo("No user workspaces yet; create one with 'earsie init'.")


@workspace_app.command("bind")
def workspace_bind(
    name: Annotated[str, typer.Argument(help="A user workspace.")],
    directory: Annotated[Path, typer.Argument(help="Default: the current directory.")] = Path("."),
    as_json: _Json = False,
) -> None:
    """Use a user workspace in a directory and every directory under it.

    Only your user's settings change; nothing is written to the directory.
    """
    folder = directory.expanduser().resolve()
    if name not in workspace.user_workspaces():
        known = ", ".join(workspace.user_workspaces()) or "none yet"
        raise _fail(f"there is no user workspace '{name}' (workspaces: {known})", NOT_FOUND)
    if not folder.is_dir():
        raise _fail(f"{folder} is not a directory", NOT_FOUND)
    found = workspace.find_project(folder)
    if found is not None:
        raise _fail(
            f"{folder} is in the project workspace kept in {found[0]}, which earsie uses there "
            "first; a binding would never be used", REFUSED,
        )  # fmt: skip
    workspace.bind(folder, name)
    if as_json:
        raise _emit({"workspace": name, "bound": str(folder)})
    typer.echo(f"Bound {folder} to workspace '{name}'")


@workspace_app.command("unbind")
def workspace_unbind(
    directory: Annotated[Path, typer.Argument(help="Default: the current directory.")] = Path("."),
    as_json: _Json = False,
) -> None:
    """Stop using a user workspace in a directory. The workspace is kept."""
    folder = directory.expanduser().resolve()
    if not workspace.unbind(folder):
        raise _fail(f"{folder} is not bound to a workspace", NOT_FOUND)
    if as_json:
        raise _emit({"unbound": str(folder)})
    typer.echo(f"Unbound {folder}")


@app.command()
def migrate(
    to: Annotated[str, typer.Option(help="'user' or 'project'.")],
    workspace_name: Annotated[
        str | None,
        typer.Option(help="With --to user: the workspace's name. Default: from the product."),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", help="Do it. Without it, only show what would happen.")
    ] = False,
    as_json: _Json = False,
) -> None:
    """Move a workspace in the old layout (earsie.toml at a repository's root).

    --to user copies it to a user workspace and binds the repository to it;
    the repository is not changed, so you remove its old files once you have
    checked the copy. --to project moves earsie.toml and requirements/ into
    the repository's .earsie/. Without --yes nothing is written.
    """
    from .services import migrate as mig

    cfg = _load(migrating=True)
    try:
        m = mig.plan(cfg, to, workspace_name)
    except ValueError as e:
        raise _fail(str(e)) from e
    except mig.Refused as e:
        raise _fail(str(e), REFUSED) from e
    if yes:
        mig.apply(m)
    out = {"to": m.to, "from": str(m.source), "root": str(m.target), "workspace": m.workspace,
           "files": m.files, "written": yes, "next": m.next if yes else None}  # fmt: skip
    if as_json:
        raise _emit(out)
    verb = (
        ("Copied" if m.to == "user" else "Moved")
        if yes
        else "Would " + ("copy" if m.to == "user" else "move")
    )
    typer.echo(f"{verb} {len(m.files)} files from {m.source} to {m.target}:")
    for f in m.files:
        typer.echo(f"  {f}")
    typer.echo(m.next if yes else "Nothing was written; run again with --yes to do it.")


# ---------------------------------------------------------------- tickets

ticket_app = typer.Typer(help="Show, create, relate and list tickets.", no_args_is_help=True)
app.add_typer(ticket_app, name="ticket")


def _ticket_dict(t) -> dict:
    return {
        "id": t.identifier,
        "provider": t.provider,
        "title": t.title,
        "description": t.description,
        "state": t.state,
        "labels": t.labels,
        "kind": t.kind,
        "url": t.url,
        "external_id": t.external_id,
        "parent": t.parent,
        "children": t.children,
        "project": t.project,
        "updated_at": t.updated_at,
        "fetched_at": t.fetched_at,
        "hash": t.short_hash,
    }


def _description(text: str | None, file: Path | None) -> str:
    if text is not None and file is not None:
        raise _fail("use --description or --description-file, not both")
    if file is not None:
        try:
            return file.read_text(encoding="utf-8")
        except OSError as e:
            raise _fail(str(e), NOT_FOUND) from e
    return text or ""


@ticket_app.command("show")
def ticket_show(
    ref: Annotated[str, typer.Argument(metavar="TICKET", help="ENG-123, BGH-7 or LOC-3.")],
    as_json: _Json = False,
) -> None:
    """Show a stored ticket: its description, labels, relations, policy and requirements.

    Shows what was last fetched; run 'earsie fetch' first for the tracker's latest.
    """
    cfg = _load()
    key = ticket_service.resolve_key(cfg, ref)
    t = tickets.load(cfg, key)
    if t is None:
        hint = "" if tickets.provider_for(cfg, key) == "local" else "; fetch it first"
        raise _fail(f"no stored ticket {key}{hint}", NOT_FOUND)
    chosen, reason = ticket_service.policy_for(cfg, t)
    derived = [{"id": e.id, "status": e.meta.get("status")} for e in reqs.derived_from(cfg, key)]
    if as_json:
        policy = {"name": chosen.name, "ears": chosen.ears, "gherkin": chosen.gherkin,
                  "reason": reason}  # fmt: skip
        raise _emit({"ticket": _ticket_dict(t), "policy": policy, "requirements": derived})
    state = f"  [{t.state}]" if t.state else ""
    typer.echo(f"{t.identifier}  {t.title}{state}")
    if t.url:
        typer.echo(f"  {t.url}")
    if t.labels:
        typer.echo(f"  labels    {', '.join(t.labels)}")
    if t.parent:
        typer.echo(f"  parent    {t.parent}")
    if t.children:
        typer.echo(f"  children  {', '.join(t.children)}")
    typer.echo(f"  policy    {chosen.name}  ({reason})")
    if derived:
        listed = ", ".join(f"{r['id']} ({r['status'] or 'no status'})" for r in derived)
        typer.echo(f"  requirements  {listed}")
    typer.echo(f"  snapshot  {t.short_hash}, fetched {t.fetched_at}")
    typer.echo("")
    typer.echo(t.description or "(no description)")


@ticket_app.command("create")
def ticket_create(
    provider: Annotated[str, typer.Argument(help="local, linear or github.")],
    title: Annotated[str, typer.Option(help="Ticket title.")],
    description: Annotated[str | None, typer.Option(help="Ticket description.")] = None,
    description_file: Annotated[
        Path | None, typer.Option(help="Read the description from a file.")
    ] = None,
    parent: Annotated[str | None, typer.Option(help="Parent ticket key.")] = None,
    team: Annotated[str | None, typer.Option(help="Linear team key, e.g. ENG.")] = None,
    repo: Annotated[str | None, typer.Option(help="GitHub repo, owner/name.")] = None,
    label: Annotated[list[str] | None, typer.Option(help="Label. Repeat for several.")] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Create it in the tracker.")] = False,
    as_json: _Json = False,
) -> None:
    """Create a ticket. In Linear or GitHub only with --yes; without it, show what is sent."""
    from . import providers

    cfg = _load()
    if provider not in providers.NAMES:
        raise _fail(f"unknown tracker '{provider}'; use one of: {', '.join(providers.NAMES)}")
    if not title.strip():
        raise _fail("a ticket needs a title")
    body = _description(description, description_file)
    scope = team or repo
    if provider != "local" and not yes:
        try:
            p = ticket_service.plan_create(cfg, provider, title, body, scope, parent, label)
        except tickets.TicketError as e:
            raise _fail(str(e), e.code) from e
        scope, parent = p.scope, p.parent
        if as_json:
            planned = {"provider": provider, "scope": scope, "title": p.title, "parent": parent,
                       "labels": p.labels, "description": body}  # fmt: skip
            raise _emit({"created": False, "would_create": planned})
        typer.echo(f"Would create in {provider}{f' ({scope})' if scope else ''}:")
        typer.echo(f"  title: {p.title}")
        if parent:
            typer.echo(f"  parent: {parent}")
        if label:
            typer.echo(f"  labels: {', '.join(label)}")
        typer.echo(_indent(body or "(no description)", 2))
        typer.echo("Nothing sent. Run again with --yes to create it.")
        return
    try:
        t = ticket_service.create(cfg, provider, title, body, scope, parent, label)
    except tickets.TicketError as e:
        raise _fail(str(e), e.code) from e
    except ProviderError as e:
        raise _provider_fail(e) from e
    if as_json:
        raise _emit({"created": True, "ticket": _ticket_dict(t)})
    where = f"  {t.url}" if t.url else ""
    typer.echo(f"Created {t.identifier}  {t.title}{where}")


@ticket_app.command("link")
def ticket_link(
    child: Annotated[str, typer.Argument(metavar="TICKET")],
    parent: Annotated[str, typer.Option(help="The new parent ticket.")],
    replace: Annotated[
        bool, typer.Option("--replace", help="Replace a parent the ticket already has.")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Change it in the tracker.")] = False,
    as_json: _Json = False,
) -> None:
    """Make TICKET a sub-ticket of --parent. In Linear or GitHub, only with --yes."""
    cfg = _load()
    try:
        key, parent_key, name = ticket_service.plan_link(cfg, child, parent)
        linked = name == "local" or yes
        if linked:
            ticket_service.link(cfg, child, parent, replace)
    except tickets.TicketError as e:
        raise _fail(str(e), e.code) from e
    except ProviderError as e:
        raise _provider_fail(e) from e
    if as_json:
        raise _emit({"ticket": key, "parent": parent_key, "linked": linked})
    if not linked:
        typer.echo(f"Would make {key} a sub-ticket of {parent_key}. Run again with --yes.")
    else:
        typer.echo(f"{key} is now a sub-ticket of {parent_key}")


@ticket_app.command("edit")
def ticket_edit(
    key: Annotated[str, typer.Argument(metavar="TICKET", help="A local ticket.")],
    title: Annotated[str | None, typer.Option(help="New title.")] = None,
    description: Annotated[str | None, typer.Option(help="New description.")] = None,
    description_file: Annotated[Path | None, typer.Option(help="Read it from a file.")] = None,
    label: Annotated[list[str] | None, typer.Option(help="Replace the labels.")] = None,
    state: Annotated[
        str | None, typer.Option(help="New state, e.g. closed (policies can match it).")
    ] = None,
    as_json: _Json = False,
) -> None:
    """Edit a local ticket. Tickets in a tracker are edited there."""
    cfg = _load()
    from .providers.local import Local

    body = (
        _description(description, description_file)
        if description is not None or description_file is not None
        else None
    )
    try:
        key = ticket_service.resolve_key(cfg, key)
        if tickets.provider_for(cfg, key) != "local":
            raise _fail(f"{key} is not a local ticket; edit it in its tracker, then fetch it")
        outcome, t = Local(cfg).edit(key, title, body, label, state)
        stale = [e.id for e in reqs.derived_from(cfg, key) if not t.hash.startswith(e.source[1])]
    except tickets.TicketError as e:
        raise _fail(str(e), e.code) from e
    except ProviderError as e:
        raise _provider_fail(e) from e
    if as_json:
        raise _emit({"ticket": _ticket_dict(t), "outcome": outcome, "source_changed": stale})
    typer.echo(f"{t.identifier}  {outcome}  {t.title}")
    if stale:
        typer.echo(f"  source changed, review needed: {', '.join(stale)}")


@ticket_app.command("list")
def ticket_list(
    as_json: _Json = False,
) -> None:
    """List stored tickets with their policy and parent."""
    cfg = _load()
    rows = []
    for t in tickets.load_all(cfg):
        chosen, _ = ticket_service.policy_for(cfg, t)
        rows.append(
            {
                "id": t.identifier,
                "provider": t.provider,
                "title": t.title,
                "state": t.state,
                "parent": t.parent,
                "children": t.children,
                "policy": chosen.name,
            }
        )
    if as_json:
        raise _emit({"tickets": rows})
    if not rows:
        typer.echo("No tickets stored.")
    width = max((len(r["id"]) for r in rows), default=0)
    for r in rows:
        parent = f"  (parent {r['parent']})" if r["parent"] else ""
        typer.echo(
            f"{r['id']:<{width}}  {r['provider']:<6}  {r['policy']:<10}  {r['title']}{parent}"
        )


@app.command()
def projects(
    provider: Annotated[str, typer.Argument(help="linear or github.")],
    as_json: _Json = False,
) -> None:
    """List the teams and projects (Linear) or repositories (GitHub) the credentials can see."""
    from . import providers

    cfg = _load()
    try:
        items = providers.get(cfg, provider).list_projects()
    except ProviderError as e:
        raise _provider_fail(e) from e
    if as_json:
        raise _emit({"provider": provider, "projects": items})
    for item in items:
        key = f"{item['key']:<10}" if item.get("key") else " " * 10
        typer.echo(f"{key}  {item.get('kind', ''):<8}  {item['name']}")


# ---------------------------------------------------------------- config


@app.command("config")
def config_(
    as_json: _Json = False,
) -> None:
    """Show the workspace in use, how it was chosen, and its settings, after checking them.

    Exits with 2 if earsie.toml has an error. Credentials are never shown:
    they come from the environment.
    """
    cfg = _load()
    github = [{"repo": repo, "key": key} for key, repo in cfg.github_repos.items()]
    data = {
        "scope": cfg.scope,
        "workspace": cfg.workspace,
        "layout": cfg.layout,
        "resolved_by": cfg.resolved_by,
        "root": str(cfg.root),
        "state_dir": str(cfg.state_dir),
        "file": str(cfg.root / config.CONFIG_NAME),
        "format": cfg.format,
        "product": {"name": cfg.product, "subjects": list(cfg.product_subjects)},
        "sources_dir": str(cfg.sources_dir),
        "components": [_component_dict(c) for c in cfg.components],
        "policies": {n: {"ears": p.ears, "gherkin": p.gherkin} for n, p in cfg.policies.items()},
        "policy_rules": [{"match": r.match, "policy": r.policy} for r in cfg.policy_rules],
        "default_policy": cfg.default_policy,
        "ticket_policies": cfg.ticket_policies,
        "rules": cfg.rule_severity,
        "vague_terms": {"extra": list(cfg.vague_extra), "ignore": list(cfg.vague_ignore)},
        "quality": {
            "weights": cfg.quality_weights,
            "pass_score": cfg.quality_pass_score,
            "disable": list(cfg.quality_disabled),
        },
        "local_key": cfg.local_key,
        "providers": {"linear": {"teams": list(cfg.linear_teams)}, "github": {"repos": github}},
    }
    if as_json:
        raise _emit({"config": data})
    named = f" '{cfg.workspace}'" if cfg.workspace else ""
    typer.echo(f"{cfg.scope} workspace{named}  ({cfg.resolved_by})")
    typer.echo(f"{data['file']}  (format {data['format']})")
    typer.echo(f"product      {cfg.product}  subjects: {', '.join(cfg.product_subjects) or '-'}")
    typer.echo(f"sources_dir  {cfg.sources_dir}")
    for c in cfg.components:
        typer.echo(f"component    {c.folder}  {c.prefix}  {' | '.join(c.subjects)}")
    for name, p in cfg.policies.items():
        default = "  (default)" if name == cfg.default_policy else ""
        typer.echo(f"policy       {name}  EARS {p.ears}, Gherkin {p.gherkin}{default}")
    for r in cfg.policy_rules:
        typer.echo(f"policy rule  {json.dumps(r.match)} -> {r.policy}")
    for key, name in cfg.ticket_policies.items():
        typer.echo(f"ticket       {key} -> {name}")
    for rule, severity in sorted(cfg.rule_severity.items()):
        typer.echo(f"rule         {rule} = {severity}")
    weights = "  ".join(f"{d} {w}" for d, w in cfg.quality_weights.items())
    disabled = f"  disabled: {', '.join(cfg.quality_disabled)}" if cfg.quality_disabled else ""
    typer.echo(f"quality      pass {cfg.quality_pass_score}  {weights}{disabled}")
    if cfg.linear_teams:
        typer.echo(f"linear       teams: {', '.join(cfg.linear_teams)}")
    for g in github:
        typer.echo(f"github       {g['repo']} -> {g['key']}")
    typer.echo(f"local        tickets {cfg.local_key}-<n>")


assert set(PATTERNS) == set(_SLOT_PROMPTS)
