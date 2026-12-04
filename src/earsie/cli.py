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
from .providers.base import Conflict, Invalid, ProviderError
from .services import requirements as reqs
from .services import tickets as ticket_service
from .services.check import Report, Result, check_repo, check_sentence
from .storage import config, tickets
from .storage import requirements as store


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(2)


def _provider_fail(error: ProviderError) -> typer.Exit:
    """Exit 2 for a wrong request, 1 for a refusal, 3 for a tracker or network failure."""
    typer.echo(f"error: {error}", err=True)
    return typer.Exit(2 if isinstance(error, Invalid) else 1 if isinstance(error, Conflict) else 3)


class _Group(TyperGroup):
    """Turns the errors any command can meet into a message and an exit code."""

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except ProviderError as e:
            raise _provider_fail(e) from e
        except (
            config.ConfigError,
            tickets.TicketError,
            store.StoreError,
            UnicodeDecodeError,
        ) as e:
            raise _fail(str(e)) from e


app = typer.Typer(
    cls=_Group,
    no_args_is_help=True,
    add_completion=False,
    help="Validate, author and organize software requirements written in EARS.",
)


def _load() -> config.Config:
    try:
        return config.load(config.find_root())
    except config.ConfigError as e:
        raise _fail(str(e)) from e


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
    path: Annotated[Path, typer.Argument(help="Directory of the requirements repo.")] = Path("."),
    name: Annotated[str | None, typer.Option(help="Product name.")] = None,
    sources_dir: Annotated[
        str | None,
        typer.Option(help="Where issue snapshots are stored: a path in the repo or outside it."),
    ] = None,
    component: Annotated[
        list[str] | None,
        typer.Option(help="'folder:PREFIX:subject phrase'. Repeat for several components."),
    ] = None,
    update_skill: Annotated[
        bool,
        typer.Option(help="In an existing repo, only refresh its copy of the Claude Code skill."),
    ] = False,
    skill: Annotated[
        bool,
        typer.Option(
            "--skill", help="Also put the Claude Code skill in this repo (see 'earsie install')."
        ),
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="With --update-skill: replace a copy you have edited.")
    ] = False,
) -> None:
    """Create earsie.toml and the requirements/ layout."""
    root = path.resolve()
    target = root / config.CONFIG_NAME
    if update_skill:
        if not target.exists():
            raise _fail(f"{target} not found; run 'earsie init' without --update-skill first")
        typer.echo(_install_skill(root, force=force))
        return
    if target.exists():
        raise _fail(f"{target} already exists")

    name = name or typer.prompt("Product name", default=root.name)
    sources_dir = sources_dir or typer.prompt(
        "Snapshot storage (path inside the repo, or outside it)",
        default=f"~/.earsie/{name}/sources",
    )
    if component:
        components = [_parse_component(c) for c in component]
    else:
        folder = typer.prompt("First component folder (e.g. platform)")
        prefix = typer.prompt("ID prefix", default=re.sub(r"[^A-Z0-9]", "", folder.upper())[:4])
        subject = typer.prompt("Subject phrase", default=f"the {folder.replace('-', ' ')}")
        components = [_parse_component(f"{folder}:{prefix}:{subject}")]

    root.mkdir(parents=True, exist_ok=True)
    target.write_text(config.render(name, sources_dir, components), encoding="utf-8")
    for c in components:
        (root / config.REQUIREMENTS_DIR / c.folder).mkdir(parents=True, exist_ok=True)
    typer.echo(f"Created {target}")
    if skill:
        _install_skill(root)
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
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Check the installation, the requirements repo and the tracker credentials."""
    from .services import doctor as doc

    checks = doc.run(online=online)
    if as_json:
        typer.echo(json.dumps([c.__dict__ for c in checks], indent=2))
    else:
        width = max(len(c.name) for c in checks)
        for c in checks:
            typer.echo(f"{c.status:<4}  {c.name:<{width}}  {c.detail}")
    raise typer.Exit(1 if any(c.status == doc.FAIL for c in checks) else 0)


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
    scenarios = f", {len(report.scenarios)} scenarios" if report.scenarios else ""
    typer.echo(
        f"{n} requirement{'s' if n != 1 else ''}{scenarios} checked: "
        f"{report.errors} error{'s' if report.errors != 1 else ''}, "
        f"{report.warnings} warning{'s' if report.warnings != 1 else ''}"
    )


@app.command()
def check(
    paths: Annotated[
        list[Path] | None, typer.Argument(help="Files or folders. Default: all requirements.")
    ] = None,
    text: Annotated[str | None, typer.Option(help="Check one sentence instead of files.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Check requirements against EARS syntax and the quality rules.

    Exits with 1 if any error is found; warnings do not change the exit code.
    """
    cfg = _load()
    if text is not None:
        parsed, findings = check_sentence(text, cfg)
        result = Result(None, None, None, parsed.text, None, parsed.pattern, findings)
        report = Report(results=[result], root=cfg.root)
    else:
        for p in paths or []:
            if not p.exists():
                raise _fail(f"{p} does not exist")
        report = check_repo(cfg, paths or [])

    if as_json:
        typer.echo(json.dumps(report.to_dict(), indent=2))
    else:
        _print_report(report)
    raise typer.Exit(1 if report.errors else 0)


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
) -> None:
    """Author a requirement from an EARS template and add it as a draft.

    With neither --response nor --text, the slots are asked interactively. The
    requirement is written only if it has no errors. With --source, the ID is
    derived from the issue (ENG-123.1) and the issue's content hash is recorded.
    """
    cfg = _load()
    snapshot = None
    if source is not None:
        snapshot = tickets.load(cfg, source)
        if snapshot is None:
            raise _fail(f"no snapshot for {source}; fetch or import the ticket first")
    if not cfg.components:
        raise _fail("no components declared in earsie.toml")
    folders = [c.folder for c in cfg.components]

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
    parsed, findings = check_sentence(sentence, cfg)

    typer.echo(sentence)
    typer.echo(f"  pattern: {parsed.pattern or 'not EARS'}")
    for f in findings:
        typer.echo(_finding_line(f))
    if any(f.severity == ERROR for f in findings):
        typer.echo("Not written: fix the errors above.", err=True)
        raise typer.Exit(1)
    if dry_run:
        return

    if snapshot is not None:
        req_id = store.next_id(cfg, snapshot.identifier, derived=True)
        source_line = f"{snapshot.identifier} @ {snapshot.short_hash}"
    else:
        req_id, source_line = store.next_id(cfg, comp.prefix), None
    path = store.append_entry(cfg, comp.folder, feature, req_id, sentence, source=source_line)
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


# ---------------------------------------------------------------- import


@app.command("import")
def import_(
    file: Annotated[
        Path | None,
        typer.Argument(help="JSON file with one issue or a list. Omit or '-' for standard input."),
    ] = None,
) -> None:
    """Store snapshots of tracker issues, and flag requirements whose issue changed.

    Each issue needs an identifier (ENG-123) and a title; description, state,
    labels, url and updatedAt are kept when present. Nothing is validated as a
    requirement, and no requirement is edited.
    """
    cfg = _load()
    try:
        raw = sys.stdin.read() if file is None or str(file) == "-" else file.read_text("utf-8")
        items = [tickets.normalize(r) for r in tickets.parse_payload(raw)]
        for t in items:
            t.provider = tickets.provider_for(cfg, t.identifier)
        _print_stored(cfg, ticket_service.store_all(cfg, items))
    except (tickets.TicketError, OSError) as e:
        raise _fail(str(e)) from e


def _print_stored(cfg: config.Config, results: list[ticket_service.Stored]) -> None:
    for r in results:
        typer.echo(f"{r.ticket.identifier}  {r.outcome:<9}  {r.ticket.title}")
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
) -> None:
    """Read tickets from Linear or GitHub and store them, as `import` does.

    Linear needs LINEAR_API_KEY; GitHub needs GITHUB_TOKEN, GH_TOKEN or a
    signed-in `gh`. Only reads; nothing in the tracker is changed.
    """
    cfg = _load()
    try:
        _print_stored(cfg, ticket_service.fetch(cfg, refs, children=children))
    except tickets.TicketError as e:
        raise _fail(str(e)) from e
    except ProviderError as e:
        raise _provider_fail(e) from e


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
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Show the link between requirements and their source ticket, and any drift."""
    cfg = _load()
    try:
        t = reqs.trace(cfg, ident, reviewed=reviewed)
    except reqs.NotFoundError as e:
        raise _fail(str(e)) from e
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
        typer.echo(
            json.dumps({"issue": issue_data, "requirements": links, "reviewed": marked}, indent=2)
        )
        return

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
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """List requirements grouped by component, feature, pattern, status or source issue."""
    cfg = _load()
    if by not in reqs.VIEWS:
        raise _fail(f"--by must be one of: {', '.join(reqs.VIEWS)}")
    groups = reqs.grouped(cfg, by, status, component)

    if as_json:
        out = [{"name": name, "requirements": rows} for name, rows in groups.items()]
        typer.echo(json.dumps({"by": by, "groups": out}, indent=2))
        return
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


def _set_status(ids: list[str], status: str) -> None:
    failed = False
    for c in reqs.set_status(_load(), ids, status):
        if c.problem:
            typer.echo(f"{c.id}: {c.problem}", err=True)
            for f in c.errors:
                typer.echo(_finding_line(f), err=True)
            failed = True
        else:
            typer.echo(f"{c.id}: {c.before or 'no status'} -> {status}")
    if failed:
        raise typer.Exit(1)


@app.command()
def approve(
    ids: Annotated[list[str], typer.Argument(metavar="ID_OR_FEATURE_FILE...")],
    scenario: Annotated[
        list[str] | None,
        typer.Option(help="With a .feature file: only this scenario. Repeat for several."),
    ] = None,
) -> None:
    """Approve requirements, or the draft scenarios of a .feature file.

    Refused for anything that has errors. Approving a scenario removes its
    @draft tag.
    """
    feature_files = [i for i in ids if i.endswith(".feature")]
    req_ids = [i for i in ids if not i.endswith(".feature")]
    if scenario and not feature_files:
        raise _fail("--scenario needs a .feature file")
    failed = False
    if feature_files:
        from .services import scenarios

        cfg = _load()
        for path in feature_files:
            result = scenarios.approve(cfg, Path(path), scenario)
            for name in result.approved:
                typer.echo(f"{path}: '{name}' draft -> approved")
            for problem in result.problems:
                typer.echo(f"{path}: {problem}", err=True)
            if not result.approved and not result.problems:
                typer.echo(f"{path}: no draft scenarios")
            failed = failed or bool(result.problems)
    if req_ids:
        try:
            _set_status(req_ids, "approved")
        except typer.Exit:
            failed = True
    if failed:
        raise typer.Exit(1)


@app.command()
def deprecate(ids: Annotated[list[str], typer.Argument(metavar="ID...")]) -> None:
    """Mark requirements as deprecated."""
    _set_status(ids, "deprecated")


# ---------------------------------------------------------------- move / add-component


@app.command()
def move(
    ids: Annotated[list[str], typer.Argument(metavar="ID...")],
    component: Annotated[str, typer.Option("--component", "-c", help="Target component folder.")],
    feature: Annotated[str, typer.Option("--feature", "-f", help="Target feature file name.")],
) -> None:
    """Move requirements to another feature file. IDs, metadata and notes are kept."""
    cfg = _load()
    if cfg.component(component) is None:
        folders = ", ".join(c.folder for c in cfg.components)
        raise _fail(f"unknown component '{component}'; declared: {folders}")
    feature = _feature_name(feature)
    failed = False
    for req_id in ids:
        matches = [e for e in store.load_all(cfg)[0] if e.id == req_id]
        if len(matches) != 1:
            problem = "not found" if not matches else "used by more than one requirement"
            typer.echo(f"{req_id}: {problem}", err=True)
            failed = True
            continue
        origin = matches[0].file
        target = store.move_entry(cfg, matches[0], component, feature)
        if target.resolve() == origin.resolve():
            typer.echo(f"{req_id}: already in {target.relative_to(cfg.root)}")
        else:
            typer.echo(
                f"{req_id}: {origin.relative_to(cfg.root)} -> {target.relative_to(cfg.root)}"
            )
    if failed:
        raise typer.Exit(1)


@app.command("add-component")
def add_component(
    spec: Annotated[str, typer.Argument(metavar="FOLDER:PREFIX:SUBJECT")],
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
        raise _fail(str(e)) from e
    (cfg.requirements_dir / comp.folder).mkdir(parents=True, exist_ok=True)
    typer.echo(f"Added component {comp.folder} ({comp.prefix}, '{comp.subjects[0]}')")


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
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Print the approved requirements of an issue as Markdown for the tracker.

    earsie does not contact the tracker; `earsie publish` or whoever runs this
    saves the text there.
    """
    cfg = _load()
    ex = reqs.export(cfg, issue)
    if not ex.approved:
        hint = f" ({ex.drafts} still draft; approve them first)" if ex.drafts else ""
        typer.echo(f"error: no approved requirements are derived from {issue}{hint}", err=True)
        raise typer.Exit(1)
    if description and ex.ticket is None:
        raise _fail(f"no snapshot for {issue}; fetch or import the ticket first")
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
        typer.echo(json.dumps(out, indent=2))
    else:
        typer.echo(full if description else ex.section, nl=False)


# ---------------------------------------------------------------- publish


@app.command()
def publish(
    ref: Annotated[str, typer.Argument(metavar="TICKET", help="ENG-123, BGH-7 or LOC-3.")],
    yes: Annotated[bool, typer.Option("--yes", help="Write the change to the ticket.")] = False,
    allow_incomplete: Annotated[
        bool, typer.Option("--allow-incomplete", help="Publish even if the policy is not met.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Write the approved requirements (and scenarios) into the ticket's description.

    Fetches the ticket, refuses if anything needs review, and shows the change.
    Only with --yes is it written, and only the managed sections change; the
    rest of the description stays as it is in the tracker.
    """
    from .services import publish as pub

    cfg = _load()
    try:
        p = pub.plan(cfg, ref, allow_incomplete=allow_incomplete)
        written, warnings = None, []
        if yes and not p.blocked and not p.unchanged:
            written, warnings = pub.apply(cfg, p)
    except tickets.TicketError as e:
        raise _fail(str(e)) from e
    except ProviderError as e:
        raise _provider_fail(e) from e

    if as_json:
        out = {
            "ticket": p.key,
            "provider": p.provider,
            "requirements": p.requirements,
            "scenarios": p.scenarios,
            "blocked": p.blocked,
            "unchanged": p.unchanged,
            "diff": p.diff,
            "written": written is not None,
            "warnings": warnings,
        }
        typer.echo(json.dumps(out, indent=2))
        raise typer.Exit(1 if p.blocked else 0)

    for reason in p.blocked:
        typer.echo(f"blocked: {reason}", err=True)
    if p.blocked:
        raise typer.Exit(1)
    if p.unchanged:
        typer.echo(f"{p.key} already shows these requirements; nothing to write.")
        return
    typer.echo(p.diff)
    if written is None:
        typer.echo(f"Nothing written. Run 'earsie publish {p.key} --yes' to update {p.provider}.")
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
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Show a ticket's policy, why it applies, and what is still missing."""
    cfg = _load()
    try:
        rows = ticket_service.status(cfg, ticket_service.resolve_key(cfg, ref), tree=tree)
    except tickets.TicketError as e:
        raise _fail(str(e)) from e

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
        typer.echo(json.dumps({"tickets": out}, indent=2))
        return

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


# ---------------------------------------------------------------- tickets

ticket_app = typer.Typer(help="Create, relate and list tickets.", no_args_is_help=True)
app.add_typer(ticket_app, name="ticket")


def _description(text: str | None, file: Path | None) -> str:
    if text is not None and file is not None:
        raise _fail("use --description or --description-file, not both")
    if file is not None:
        try:
            return file.read_text(encoding="utf-8")
        except OSError as e:
            raise _fail(str(e)) from e
    return text or ""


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
        typer.echo(f"Would create in {provider}{f' ({scope})' if scope else ''}:")
        typer.echo(f"  title: {title}")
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
        raise _fail(str(e)) from e
    except ProviderError as e:
        raise _provider_fail(e) from e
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
) -> None:
    """Make TICKET a sub-ticket of --parent. In Linear or GitHub, only with --yes."""
    cfg = _load()
    try:
        key = ticket_service.resolve_key(cfg, child)
        if tickets.provider_for(cfg, key) != "local" and not yes:
            typer.echo(f"Would make {key} a sub-ticket of {parent}. Run again with --yes.")
            return
        ticket_service.link(cfg, child, parent, replace)
    except tickets.TicketError as e:
        raise _fail(str(e)) from e
    except ProviderError as e:
        raise _provider_fail(e) from e
    typer.echo(f"{key} is now a sub-ticket of {ticket_service.resolve_key(cfg, parent)}")


@ticket_app.command("edit")
def ticket_edit(
    key: Annotated[str, typer.Argument(metavar="TICKET", help="A local ticket.")],
    title: Annotated[str | None, typer.Option(help="New title.")] = None,
    description: Annotated[str | None, typer.Option(help="New description.")] = None,
    description_file: Annotated[Path | None, typer.Option(help="Read it from a file.")] = None,
    label: Annotated[list[str] | None, typer.Option(help="Replace the labels.")] = None,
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
        outcome, t = Local(cfg).edit(key, title, body, label)
        stale = [e.id for e in reqs.derived_from(cfg, key) if not t.hash.startswith(e.source[1])]
    except tickets.TicketError as e:
        raise _fail(str(e)) from e
    except ProviderError as e:
        raise _provider_fail(e) from e
    typer.echo(f"{t.identifier}  {outcome}  {t.title}")
    if stale:
        typer.echo(f"  source changed, review needed: {', '.join(stale)}")


@ticket_app.command("list")
def ticket_list(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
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
        typer.echo(json.dumps({"tickets": rows}, indent=2))
        return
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
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """List the teams and projects (Linear) or repositories (GitHub) the credentials can see."""
    from . import providers

    cfg = _load()
    try:
        items = providers.get(cfg, provider).list_projects()
    except ProviderError as e:
        raise _provider_fail(e) from e
    if as_json:
        typer.echo(json.dumps({"provider": provider, "projects": items}, indent=2))
        return
    for item in items:
        key = f"{item['key']:<10}" if item.get("key") else " " * 10
        typer.echo(f"{key}  {item.get('kind', ''):<8}  {item['name']}")


assert set(PATTERNS) == set(_SLOT_PROMPTS)
