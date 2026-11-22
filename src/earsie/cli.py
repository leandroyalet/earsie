from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Annotated

import typer

from . import config, store
from .check import Report, Result, check_repo, check_sentence
from .ears import ORDER, PATTERNS, build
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
) -> None:
    """Create earsie.toml and the requirements/ layout."""
    root = path.resolve()
    target = root / config.CONFIG_NAME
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
    dry_run: Annotated[bool, typer.Option(help="Show the sentence; write nothing.")] = False,
) -> None:
    """Author a requirement from an EARS template and add it as a draft.

    With no --response, the slots are asked interactively. The requirement is
    written only if it has no errors.
    """
    cfg = _load()
    if not cfg.components:
        raise _fail("no components declared in earsie.toml")
    folders = [c.folder for c in cfg.components]

    if component is None:
        component = folders[0] if len(folders) == 1 else _choose("Component", folders)
    comp = cfg.component(component)
    if comp is None:
        raise _fail(f"unknown component '{component}'; declared: {', '.join(folders)}")

    feature = feature or typer.prompt("Feature (file name, e.g. login)")
    feature = re.sub(r"[\s_]+", "-", feature.strip().lower()).removesuffix(".md")
    if not store.FEATURE_RE.match(feature):
        raise _fail(f"feature '{feature}' must be lower-case letters, digits and hyphens")

    slots = {"where": where, "while": while_, "when": when, "if": if_}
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
    sentence = build(" ".join(subject.split()), _clean(response, "shall"), clauses)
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

    req_id = store.next_id(cfg, comp.prefix)
    path = store.append_entry(cfg, comp.folder, feature, req_id, sentence)
    typer.echo(f"Added {req_id} (draft) to {path.relative_to(cfg.root)}")


assert set(PATTERNS) == set(_SLOT_PROMPTS)
