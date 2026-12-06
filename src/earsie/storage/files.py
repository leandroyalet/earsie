"""Writing files safely: whole or not at all, and one earsie command at a time.

Agents run commands in parallel. Without a lock, two `earsie new` calls read
the same ID counter and both write; without atomic writes, a reader can see a
half-written file. Every command that changes the repo holds `repo_lock`, and
every file earsie writes goes through `write_atomic`.
"""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

LOCK_TIMEOUT = 120.0  # seconds; a fetch of a large tree can take a while


class LockTimeout(Exception):
    pass


def write_atomic(path: Path, data: bytes) -> None:
    """Replace `path` with `data` in one step. The file keeps its permissions;
    a new file gets the usual ones. A symbolic link is followed, not replaced."""
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        mode = target.stat().st_mode & 0o7777
    else:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_text_atomic(path: Path, text: str) -> None:
    write_atomic(path, text.encode("utf-8"))


def lock_path(root: Path, state_dir: Path | None = None, git: bool = True) -> Path:
    """One lock per workspace, the same for every process whatever its temp
    directory (agents' sandboxes differ). A project workspace's is in the git
    folder of its working tree, where git never sees it; a user workspace's
    (git=False), or one not in git, is in its state directory."""
    fallback = (state_dir or root / ".earsie") / "earsie.lock"
    if not git:
        return fallback
    for folder in (root, *root.parents):
        dot_git = folder / ".git"
        if dot_git.is_dir():
            return dot_git / "earsie.lock"
        if dot_git.is_file():  # a worktree or submodule: "gitdir: <path>"
            text = dot_git.read_text(encoding="utf-8", errors="replace").strip()
            if text.startswith("gitdir:"):
                gitdir = Path(text.removeprefix("gitdir:").strip())
                return (gitdir if gitdir.is_absolute() else folder / gitdir) / "earsie.lock"
    return fallback


@contextlib.contextmanager
def repo_lock(
    root: Path, timeout: float | None = None, state_dir: Path | None = None, git: bool = True
) -> Iterator[None]:
    """Hold the workspace's lock; wait for another earsie command to finish first."""
    timeout = LOCK_TIMEOUT if timeout is None else timeout
    path = lock_path(root, state_dir, git)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        deadline = time.monotonic() + timeout
        while not _try_lock(f):
            if time.monotonic() > deadline:
                raise LockTimeout(
                    f"another earsie command has been changing {root} for {timeout:.0f}s; "
                    "try again when it has finished"
                )
            time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(f)


if sys.platform == "win32":  # pragma: no cover - exercised on Windows only
    import msvcrt

    def _try_lock(f) -> bool:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(f) -> bool:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
