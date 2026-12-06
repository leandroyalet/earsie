"""Move a workspace in the older layout (earsie.toml at a repository's root,
state in .earsie/) to a user workspace or into the repository's .earsie/.

To a user workspace the files are copied and the repository is left as it
is: the user removes the old files once the copy is checked. Into .earsie/
the configuration and requirements are moved, since they stay in the same
repository. Nothing is written until `apply`.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..storage import config, workspace
from ..storage.config import CONFIG_NAME, REQUIREMENTS_DIR, Config
from ..storage.files import write_text_atomic

GITIGNORE = "earsie.lock\n"


class Refused(Exception):
    pass


@dataclass
class Migration:
    to: str  # "user" or "project"
    source: Path  # the repository with the old layout
    target: Path  # the new workspace root
    workspace: str | None
    toml: str  # the new earsie.toml
    copies: list[tuple[Path, Path]] = field(default_factory=list)  # (from, to), files

    @property
    def files(self) -> list[str]:
        return [str(src.relative_to(self.source)) for src, _ in self.copies]

    @property
    def next(self) -> str:
        if self.to == "user":
            return (
                f"{self.source} still has its old files, which earsie uses there before the "
                f"user workspace. Once you have checked the copy in {self.target}, remove "
                f"{CONFIG_NAME}, {REQUIREMENTS_DIR}/ and .earsie/ from the repository "
                "(and commit the removal)."
            )
        return "Commit the move: earsie.toml and requirements/ are now in .earsie/."


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []


def _set_key(text: str, key: str, value: str) -> str:
    """Set a top-level key of earsie.toml, keeping the rest of the text."""
    table = re.search(r"^\s*\[", text, re.M)
    head, tail = (text[: table.start()], text[table.start() :]) if table else (text, "")
    line = f"{key} = {value}"
    pattern = re.compile(rf"^{key}\s*=.*$", re.M)
    if pattern.search(head):
        head = pattern.sub(lambda _: line, head, count=1)
    else:
        head = f"{line}\n{head}"
    return head + tail


def _inside(path: Path, folder: Path) -> bool:
    return path.resolve().is_relative_to(folder.resolve())


def _sources_dir(cfg: Config, raw: str | None, to: str, target: Path, product_name: str) -> str:
    """sources_dir for the new earsie.toml, where the snapshots will be.

    Snapshots in the repository are copied with it (to user) or stay where they
    are, inside requirements/ if they were (to project). Outside it they stay,
    and the path keeps the form it had: '~/...' and absolute paths as written,
    so a committed file never names the home of whoever migrated it."""
    source = cfg.root
    if _inside(cfg.sources_dir, source):
        if to == "user":
            return "sources"
        now = cfg.sources_dir.resolve()
        old_requirements = (source / REQUIREMENTS_DIR).resolve()
        if now.is_relative_to(old_requirements):  # requirements/ moves into .earsie/
            now = target.resolve() / REQUIREMENTS_DIR / now.relative_to(old_requirements)
        return Path(os.path.relpath(now, target.resolve())).as_posix()
    if raw is None:  # the old default, as earsie read it: the name as written
        return f"~/.earsie/{product_name}/sources"
    if raw.startswith("~") or Path(raw).is_absolute():
        return raw
    if to == "user":
        return str(cfg.sources_dir.resolve())  # relative to a repository: not from elsewhere
    return Path(os.path.relpath(cfg.sources_dir.resolve(), target.resolve())).as_posix()


def plan(cfg: Config, to: str, name: str | None = None) -> Migration:
    """What migrating this workspace would do. ValueError for a wrong request,
    Refused when it cannot be done here."""
    if to not in ("user", "project"):
        raise ValueError("--to must be 'user' or 'project'")
    if cfg.layout != "legacy":
        raise ValueError(
            f"the workspace in {cfg.root} is not in the old layout (earsie.toml at a "
            "repository's root); there is nothing to migrate"
        )
    source = cfg.root
    if to == "user":
        name = workspace.check_name(name or workspace.slug(cfg.product))
        target = workspace.user_root(name)
        if target.exists():
            raise Refused(f"workspace '{name}' already exists in {target}; choose another name "
                          "with --workspace-name")  # fmt: skip
    else:
        name, target = None, source / workspace.PROJECT_DIR
        if target.joinpath(CONFIG_NAME).exists():
            raise Refused(f"{target / CONFIG_NAME} already exists; move it away first")
        # An interrupted move has put requirements/ in .earsie/ already: finish it.
        resuming = (target / REQUIREMENTS_DIR).is_dir() and not (source / REQUIREMENTS_DIR).exists()
        if (target / REQUIREMENTS_DIR).exists() and not resuming:
            raise Refused(f"{target / REQUIREMENTS_DIR} already exists; move it away first")

    text = (source / CONFIG_NAME).read_text(encoding="utf-8")
    data = tomllib.loads(text)
    sources = _sources_dir(cfg, data.get("sources_dir"), to, target, data["product"]["name"])
    text = _set_key(_set_key(text, "sources_dir", config.toml_string(sources)), "format",
                    str(config.FORMAT))  # fmt: skip
    config.parse(target, text)  # the new file must load before anything is written

    m = Migration(to, source, target, name, text)
    m.copies.append((source / CONFIG_NAME, target / CONFIG_NAME))
    for f in _files(source / REQUIREMENTS_DIR):
        m.copies.append((f, target / f.relative_to(source)))
    if to == "user":
        state = cfg.state_dir
        if (state / "ids.json").is_file():
            m.copies.append((state / "ids.json", target / "ids.json"))
        for f in _files(state / "tickets"):
            m.copies.append((f, target / f.relative_to(state)))
        if _inside(cfg.sources_dir, source):
            for f in _files(cfg.sources_dir):
                m.copies.append((f, target / "sources" / f.relative_to(cfg.sources_dir)))
    return m


def apply(m: Migration) -> None:
    if m.to == "user":
        _to_user(m)
    else:
        _to_project(m)


def _to_user(m: Migration) -> None:
    """Build the workspace beside its final place, then rename it there: it
    appears whole or not at all. The repository is not changed."""
    tmp = m.target.with_name(f".{m.target.name}.tmp-{os.getpid()}")
    try:
        for src, dst in m.copies:
            dst = tmp / dst.relative_to(m.target)
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.name == CONFIG_NAME and src.parent == m.source:
                write_text_atomic(dst, m.toml)
            else:
                shutil.copy2(src, dst)
        (tmp / REQUIREMENTS_DIR).mkdir(exist_ok=True)
        os.replace(tmp, m.target)
    finally:
        with contextlib.suppress(OSError):
            shutil.rmtree(tmp)
    workspace.bind(m.source, m.workspace)


def _to_project(m: Migration) -> None:
    """requirements/ moves in one rename; the new earsie.toml is written before
    the old one goes, so the configuration is never missing."""
    m.target.mkdir(exist_ok=True)
    if (m.source / REQUIREMENTS_DIR).is_dir():
        os.replace(m.source / REQUIREMENTS_DIR, m.target / REQUIREMENTS_DIR)
    write_text_atomic(m.target / CONFIG_NAME, m.toml)
    (m.source / CONFIG_NAME).unlink()
    if not (m.target / ".gitignore").exists():
        write_text_atomic(m.target / ".gitignore", GITIGNORE)
