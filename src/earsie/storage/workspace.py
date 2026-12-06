"""Where workspaces are, and which one a command uses.

A workspace is a directory holding earsie.toml, requirements/, the ID
counters, local tickets and (by default) snapshots. It is in one of two scopes:

- user (the default): `<data dir>/workspaces/<name>/`, outside every
  repository. Code directories are bound to it in the user's settings,
  `<config dir>/config.toml`, so no repository needs a file for it.
- project (opt-in): `<repo>/.earsie/`, committed and shared by a team. An
  older layout, earsie.toml at the repository root with its state in
  `<repo>/.earsie/`, is read as a project workspace too.

A command uses one workspace, never a mix. The first of these wins:

1. `--workspace NAME`, then the EARSIE_WORKSPACE variable: that user workspace.
2. A project workspace in the current directory or the nearest one above it.
3. The user workspace bound to the current directory or the nearest one above it.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .config import CONFIG_NAME, ConfigError, toml_string
from .files import repo_lock, write_text_atomic

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
PROJECT_DIR = ".earsie"  # a project workspace's directory in its repository
ENV = "EARSIE_WORKSPACE"
SETTINGS = "config.toml"


@dataclass(frozen=True)
class Location:
    root: Path
    scope: str  # "user" or "project"
    name: str | None  # a user workspace's name
    reason: str  # how it was chosen, for `earsie config`


def user_dirs(
    platform: str | None = None, env: Mapping[str, str] | None = None, home: Path | None = None
) -> tuple[Path, Path]:
    """(config dir, data dir) of earsie for this user, as the platform expects:
    XDG on Linux, Application Support on macOS (XDG when set), AppData on Windows."""
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    home = Path.home() if home is None else home

    def xdg(var: str) -> Path | None:
        value = env.get(var, "")
        return Path(value) if value and Path(value).is_absolute() else None  # the spec: else unset

    if platform == "win32":
        config = Path(env["APPDATA"]) if env.get("APPDATA") else home / "AppData" / "Roaming"
        data = Path(env["LOCALAPPDATA"]) if env.get("LOCALAPPDATA") else home / "AppData" / "Local"
    elif platform == "darwin":
        base = home / "Library" / "Application Support"
        config, data = xdg("XDG_CONFIG_HOME") or base, xdg("XDG_DATA_HOME") or base
    else:
        config = xdg("XDG_CONFIG_HOME") or home / ".config"
        data = xdg("XDG_DATA_HOME") or home / ".local" / "share"
    return config / "earsie", data / "earsie"


def workspaces_dir() -> Path:
    return user_dirs()[1] / "workspaces"


def user_root(name: str) -> Path:
    return workspaces_dir() / name


def user_workspaces() -> list[str]:
    folder = workspaces_dir()
    if not folder.is_dir():
        return []
    return sorted(  # not a migration's temporary directory, nor anything else
        p.name for p in folder.iterdir() if NAME_RE.match(p.name) and (p / CONFIG_NAME).is_file()
    )


def check_name(name: str) -> str:
    if not NAME_RE.match(name):
        raise ValueError(f"workspace name '{name}' must be lower-case letters, digits and hyphens")
    return name


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


# ---------------------------------------------------------------- bindings


def _settings() -> Path:
    return user_dirs()[0] / SETTINGS


def bindings() -> dict[Path, str]:
    """Directories bound to user workspaces, from the user's settings."""
    path = _settings()
    if not path.is_file():
        return {}
    try:
        table = tomllib.loads(path.read_text(encoding="utf-8")).get("bindings", {})
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as e:
        raise ConfigError(f"{path} cannot be read: {e}") from e
    if not isinstance(table, dict) or not all(isinstance(v, str) for v in table.values()):
        raise ConfigError(f'{path}: [bindings] must map directories to names, "dir" = "name"')
    return {Path(k): v for k, v in table.items()}


def save_bindings(table: dict[Path, str]) -> None:
    lines = [
        "# earsie user settings, written by 'earsie init' and 'earsie workspace bind'.",
        "# Each directory, and every directory under it, uses the user workspace named.",
        "[bindings]",
        *(f"{toml_string(str(k))} = {toml_string(v)}" for k, v in sorted(table.items())),
    ]
    write_text_atomic(_settings(), "\n".join(lines) + "\n")


def _settings_lock():
    """Bindings are read, changed and written back: one change at a time."""
    folder = user_dirs()[0]
    return repo_lock(folder, state_dir=folder, git=False)


def bind(directory: Path, name: str) -> None:
    with _settings_lock():
        table = bindings()
        table[directory.resolve()] = name
        save_bindings(table)


def unbind(directory: Path) -> bool:
    with _settings_lock():
        table = bindings()
        if table.pop(directory.resolve(), None) is None:
            return False
        save_bindings(table)
        return True


# ---------------------------------------------------------------- finding one


def project_at(directory: Path) -> Path | None:
    """The root of the project workspace kept in this directory, if any."""
    if (directory / PROJECT_DIR / CONFIG_NAME).is_file():
        return directory / PROJECT_DIR
    if (directory / CONFIG_NAME).is_file():
        return directory  # the older layout
    return None


def find_project(start: Path) -> tuple[Path, Path] | None:
    """(directory, workspace root) of the nearest project workspace at or above start."""
    for folder in (start, *start.parents):
        root = project_at(folder)
        if root is not None:
            return folder, root
    return None


def named(name: str, reason: str) -> Location:
    try:
        check_name(name)
    except ValueError as e:
        raise ConfigError(str(e)) from e
    root = user_root(name)
    if not (root / CONFIG_NAME).is_file():
        known = ", ".join(user_workspaces()) or "none yet"
        raise ConfigError(f"There is no user workspace '{name}' (workspaces: {known}).")
    return Location(root, "user", name, reason)


def resolve(start: Path | None = None, selected: str | None = None) -> Location:
    """The workspace a command uses; see the module's description for the order."""
    here = (start or Path.cwd()).resolve()
    if selected:
        return named(selected, f"--workspace {selected}")
    if env := os.environ.get(ENV, "").strip():
        return named(env, f"{ENV}={env}")
    found = find_project(here)
    if found is not None:
        folder, root = found
        # Inside a user workspace itself, which may be a link to elsewhere.
        for name in user_workspaces():
            if user_root(name).resolve() == root.resolve():
                return Location(user_root(name), "user", name, f"found in {folder}")
        return Location(root, "project", None, f"found in {folder}")
    table = bindings()
    bound = [d for d in table if d == here or d in here.parents]
    if bound:
        folder = max(bound, key=lambda d: len(d.parts))
        name = table[folder]
        reason = f"{folder} is bound to workspace '{name}'"
        if not (user_root(name) / CONFIG_NAME).is_file():
            raise ConfigError(
                f"{reason}, which does not exist any more. Run 'earsie workspace unbind "
                f"{folder}', then bind another workspace or create one with 'earsie init'."
            )
        return Location(user_root(name), "user", name, reason)
    known = ", ".join(user_workspaces()) or "none yet"
    raise ConfigError(
        f"No earsie workspace for {here}. Run 'earsie init' to create one, "
        f"'earsie workspace bind NAME' to use an existing one here (workspaces: {known}), "
        "or pass --workspace NAME."
    )
