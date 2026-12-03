from __future__ import annotations

import json
import os
import re
import sys
from importlib import resources
from pathlib import Path
from typing import Annotated

import typer

from . import config, linear, sources, store
from .check import Report, Result, check_repo, check_sentence
from .ears import ORDER, PATTERNS, build, parse
from .model import ERROR, Finding

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Validate, author and organize software requirements written in EARS.",
)


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(2)


def _load() -> config.Config:
    try:
        return config.load(config.find_root())
    except config.ConfigError as e:
        raise _fail(str(e)) from e


# ---------------------------------------------------------------- init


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


SKILL_PATH = Path(".claude") / "skills" / "earsie" / "SKILL.md"


def _install_skill(root: Path) -> Path:
    """Copy the Claude Code skill shipped with earsie into a requirements repo."""
    target = root / SKILL_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    source = resources.files("earsie") / "skill" / "SKILL.md"
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    return target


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
        typer.Option(help="In an existing repo, only refresh the Claude Code skill."),
    ] = False,
) -> None:
    """Create earsie.toml, the requirements/ layout and the Claude Code skill."""
    root = path.resolve()
    target = root / config.CONFIG_NAME
    if update_skill:
        if not target.exists():
            raise _fail(f"{target} not found; run 'earsie init' without --update-skill first")
        typer.echo(f"Updated {_install_skill(root).relative_to(root)}")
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
    typer.echo(f"Created {_install_skill(root).relative_to(root)}  (Claude Code skill)")
    for c in components:
        typer.echo(
            f"Created {config.REQUIREMENTS_DIR}/{c.folder}/  ({c.prefix}, '{c.subjects[0]}')"
        )


# ---------------------------------------------------------------- check


def _finding_line(f: Finding) -> str:
    note = "  (low confidence)" if f.confidence == "low" else ""
    return f"  {f.severity:<7}  {f.rule:<20} {f.message}{note}"


def _print_report(report: Report) -> None:
    for p in report.problems:
        typer.echo(f"{p.file.relative_to(report.root)}:{p.line}")
        typer.echo(_finding_line(p.finding))
    for r in report.results:
        if not r.findings:
            continue
        where = f"{r.file}:{r.line}  {r.id}" if r.file else "(text)"
        typer.echo(f"{where}  [{r.pattern or 'not EARS'}]")
        for f in r.findings:
            typer.echo(_finding_line(f))
    n = len(report.results)
    typer.echo(
        f"{n} requirement{'s' if n != 1 else ''} checked: "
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
        snapshot = sources.load(cfg, source)
        if snapshot is None:
            raise _fail(f"no snapshot for {source}; import the issue first with 'earsie import'")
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
        snapshots = [sources.normalize(r) for r in sources.parse_payload(raw)]
    except (sources.SourceError, OSError) as e:
        raise _fail(str(e)) from e
    _store(cfg, snapshots)


def _store(cfg: config.Config, snapshots: list[sources.Snapshot]) -> None:
    for snap in snapshots:
        key = sources.ISSUE_RE.match(snap.identifier).group(1)
        if key in cfg.prefixes:
            raise _fail(
                f"{snap.identifier}: team key '{key}' is also a component prefix in earsie.toml; "
                "rename the prefix so the two kinds of ID cannot be confused"
            )

    entries = store.load_all(cfg)[0]
    for snap in snapshots:
        outcome, previous = sources.save(cfg, snap)
        typer.echo(f"{snap.identifier}  {outcome:<9}  {snap.title}")
        stale = [
            e.id
            for e in entries
            if e.source and e.source[0] == snap.identifier and not snap.hash.startswith(e.source[1])
        ]
        if stale:
            typer.echo(f"  source changed, review needed: {', '.join(stale)}")
            if outcome == "changed":
                typer.echo(_indent(sources.diff(previous, snap), 4))
    n = len(snapshots)
    typer.echo(f"{n} issue{'s' if n != 1 else ''} stored in {sources.directory(cfg)}")


@app.command()
def fetch(
    issues: Annotated[list[str], typer.Argument(help="Issue identifiers, for example ENG-123.")],
) -> None:
    """Read issues from Linear and store them, as `import` does.

    Needs a Linear API key with the Read permission in LINEAR_API_KEY. Sends one
    read-only query per issue; nothing in Linear is changed.
    """
    cfg = _load()
    key = os.environ.get(linear.KEY_VAR, "").strip()
    if not key:
        raise _fail(
            f"{linear.KEY_VAR} is not set; create a personal API key in Linear "
            "(Settings > Account > Security & Access) and export it"
        )
    try:
        snapshots = [sources.normalize(linear.fetch(i.strip().upper(), key)) for i in issues]
    except sources.SourceError as e:
        raise _fail(str(e)) from e
    _store(cfg, snapshots)


def _indent(text: str, by: int) -> str:
    return "\n".join(" " * by + line for line in text.splitlines())


# ---------------------------------------------------------------- trace


def _link(cfg: config.Config, entry: store.Entry) -> dict:
    """A requirement with the state of its source issue."""
    row = {
        "id": entry.id,
        "status": entry.meta.get("status"),
        "file": str(entry.file.relative_to(cfg.root)),
        "line": entry.line,
        "text": entry.text,
        "source": None,
        "source_state": None,
        "diff": None,
    }
    if entry.source:
        issue, recorded = entry.source
        row["source"] = issue
        row["source_state"] = state = sources.drift(cfg, issue, recorded)
        if state == sources.CHANGED:
            old = sources.load(cfg, issue, recorded)
            if old:
                row["diff"] = sources.diff(old, sources.load(cfg, issue))
    return row


_STATE_TEXT = {
    sources.CURRENT: "source unchanged",
    sources.CHANGED: "SOURCE CHANGED, review needed",
    sources.MISSING: "snapshot not found",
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
    """Show the link between requirements and their source issue, and any drift."""
    cfg = _load()
    entries = store.load_all(cfg)[0]
    selected = [e for e in entries if e.id == ident]
    if selected:
        issue = selected[0].source[0] if selected[0].source else None
    else:
        issue = ident
        selected = [e for e in entries if e.source and e.source[0] == ident]
        if not selected and sources.load(cfg, ident) is None:
            raise _fail(f"'{ident}' is neither a requirement ID nor an imported issue")
    snap = sources.load(cfg, issue) if issue else None

    marked = []
    if reviewed:
        for e in selected:
            if snap and e.source and sources.drift(cfg, *e.source) == sources.CHANGED:
                store.set_meta(e, "source", f"{snap.identifier} @ {snap.short_hash}")
                marked.append(e.id)
    links = [_link(cfg, e) for e in selected]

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
        if row["diff"]:
            typer.echo(_indent(row["diff"], 4))
        elif row["source_state"] == sources.CHANGED:
            typer.echo("    The earlier snapshot is not available, so the change cannot be shown.")
    for req_id in marked:
        typer.echo(f"Marked {req_id} as reviewed against {snap.identifier} @ {snap.short_hash}")
    if reviewed and not marked:
        typer.echo("Nothing to mark: no requirement here has a changed source.")


# ---------------------------------------------------------------- list

_VIEWS = ("component", "feature", "pattern", "status", "source")


@app.command("list")
def list_(
    by: Annotated[str, typer.Option(help=f"Group by: {', '.join(_VIEWS)}.")] = "component",
    status: Annotated[str | None, typer.Option(help="Only this status.")] = None,
    component: Annotated[
        str | None, typer.Option("--component", "-c", help="Only this component folder.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """List requirements grouped by component, feature, pattern, status or source issue."""
    cfg = _load()
    if by not in _VIEWS:
        raise _fail(f"--by must be one of: {', '.join(_VIEWS)}")

    groups: dict[str, list[dict]] = {}
    for entry in store.load_all(cfg)[0]:
        parts = entry.file.relative_to(cfg.requirements_dir).with_suffix("").parts
        row = _link(cfg, entry) | {
            "component": parts[0] if len(parts) > 1 else None,
            "feature": "/".join(parts),
            "pattern": parse(entry.text, cfg.subjects).pattern if entry.text else None,
        }
        del row["diff"]
        if status and row["status"] != status:
            continue
        if component and row["component"] != component:
            continue
        groups.setdefault(str(row[by] or f"(no {by})"), []).append(row)

    if as_json:
        out = [{"name": name, "requirements": rows} for name, rows in sorted(groups.items())]
        typer.echo(json.dumps({"by": by, "groups": out}, indent=2))
        return
    if not groups:
        typer.echo("No requirements.")
    for name, rows in sorted(groups.items()):
        typer.echo(f"{name} ({len(rows)})")
        width = max(len(r["id"]) for r in rows)
        for r in rows:
            flag = "  [source changed]" if r["source_state"] == sources.CHANGED else ""
            typer.echo(
                f"  {r['id']:<{width}}  {r['status'] or '-':<10}  "
                f"{r['pattern'] or 'not EARS':<18}  {r['text']}{flag}"
            )


# ---------------------------------------------------------------- approve / deprecate


def _set_status(ids: list[str], status: str) -> None:
    cfg = _load()
    failed = False
    for req_id in ids:
        matches = [e for e in store.load_all(cfg)[0] if e.id == req_id]
        if len(matches) != 1:
            problem = "not found" if not matches else "used by more than one requirement"
            typer.echo(f"{req_id}: {problem}", err=True)
            failed = True
            continue
        entry = matches[0]
        if status == "approved":
            result = next(r for r in check_repo(cfg, [entry.file]).results if r.line == entry.line)
            errors = [
                f for f in result.findings if f.severity == ERROR and f.rule != "format-status"
            ]
            if errors:
                typer.echo(f"{req_id}: not approved, it has errors:", err=True)
                for f in errors:
                    typer.echo(_finding_line(f), err=True)
                failed = True
                continue
        before = entry.meta.get("status") or "no status"
        store.set_meta(entry, "status", status)
        typer.echo(f"{req_id}: {before} -> {status}")
    if failed:
        raise typer.Exit(1)


@app.command()
def approve(ids: Annotated[list[str], typer.Argument(metavar="ID...")]) -> None:
    """Mark requirements as approved. Refused for a requirement that has errors."""
    _set_status(ids, "approved")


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

    earsie does not contact the tracker; whoever runs this saves the text there.
    """
    cfg = _load()
    derived = [e for e in store.load_all(cfg)[0] if e.source and e.source[0] == issue]
    approved = sorted(
        (e for e in derived if e.meta.get("status") == "approved"),
        key=lambda e: int(store.ID_RE.match(e.id).group(3) or 0),
    )
    if not approved:
        drafts = sum(e.meta.get("status") == "draft" for e in derived)
        hint = f" ({drafts} still draft; approve them first)" if drafts else ""
        typer.echo(f"error: no approved requirements are derived from {issue}{hint}", err=True)
        raise typer.Exit(1)

    section = sources.render_section([(e.id, e.text) for e in approved])
    snap = sources.load(cfg, issue)
    if description and snap is None:
        raise _fail(f"no snapshot for {issue}; import the issue first with 'earsie import'")
    full = sources.with_section(snap.description, section) if snap else None
    stale = [e.id for e in approved if sources.drift(cfg, *e.source) == sources.CHANGED]
    if stale:
        typer.echo(
            f"warning: the issue changed after these were written: {', '.join(stale)}. "
            f"Review with 'earsie trace {issue}'.",
            err=True,
        )

    if as_json:
        out = {
            "issue": issue,
            "requirements": [{"id": e.id, "text": e.text} for e in approved],
            "section": section,
            "description": full,
            "source_changed": stale,
        }
        typer.echo(json.dumps(out, indent=2))
    else:
        typer.echo(full if description else section, nl=False)


assert set(PATTERNS) == set(_SLOT_PROMPTS)
