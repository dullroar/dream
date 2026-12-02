"""Find the Git repository of a path and give it a stable local identity.

The identity is local. `clone_id` is a hash of the real path of the common Git
directory. `worktree_id` is a hash of the real path of the work tree. The remote
names and the remote URLs are information only. No code must use them to decide
that two repositories are the same.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from dream.errors import DreamError, UsageError

# Variables that point Git at a repository other than the one of the path.
_GIT_LOCATION_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
)

_REMOTE_URL_KEY = re.compile(r"^remote\.(.+)\.url$", re.DOTALL)
_URL_PASSWORD = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://[^/@:]*):[^/@]*@")


@dataclass(frozen=True)
class RepoIdentity:
    """The local identity of one Git work tree."""

    root: Path
    git_dir: Path
    common_dir: Path
    head: str
    branch: str
    remotes: Mapping[str, str] = field(default_factory=dict)
    clone_id: str = ""
    worktree_id: str = ""
    is_submodule: bool = False


def _git_environment() -> dict[str, str]:
    env = dict(os.environ)
    for name in _GIT_LOCATION_VARIABLES:
        env.pop(name, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git in `cwd` with a list of arguments and no shell."""
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            env=_git_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="surrogateescape",
            check=False,
        )
    except FileNotFoundError as exc:
        raise DreamError("Cannot run git. Install Git and make sure that it is on the PATH.") from exc
    except OSError as exc:
        raise DreamError(f"Cannot run git in {cwd}: {exc}") from exc


def _real_path(text: str, base: Path) -> Path:
    """Return the real path of a path that git printed. A relative path is relative to `base`."""
    path = Path(text)
    if not path.is_absolute():
        path = base / path
    return Path(os.path.realpath(path))


def _path_id(path: Path) -> str:
    text = os.path.normcase(str(path))
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()


def _without_password(url: str) -> str:
    """Remove a password from a URL that has a user name and a password before the host."""
    return _URL_PASSWORD.sub(r"\1@", url)


def _read_remotes(cwd: Path) -> dict[str, str]:
    result = _run_git(cwd, "config", "-z", "--get-regexp", r"^remote\..*\.url$")
    remotes: dict[str, str] = {}
    if result.returncode != 0:
        return remotes
    for entry in result.stdout.split("\0"):
        key, separator, value = entry.partition("\n")
        match = _REMOTE_URL_KEY.match(key)
        if not separator or match is None:
            continue
        # A remote can have more than one URL. The first one is the fetch URL.
        remotes.setdefault(match.group(1), _without_password(value))
    return remotes


def resolve(path: str | os.PathLike[str]) -> RepoIdentity:
    """Return the identity of the Git work tree that contains `path`.

    A path in a submodule gives the submodule, with `is_submodule = True`.
    The result has no data from the parent repository.
    Raise UsageError if the path is not in a Git work tree.
    """
    start = Path(path)
    if not start.exists():
        raise UsageError(f"The path does not exist: {start}")
    cwd = start if start.is_dir() else start.parent
    cwd = Path(os.path.realpath(cwd))

    result = _run_git(cwd, "rev-parse", "--show-toplevel")
    top = result.stdout.rstrip("\r\n")
    if result.returncode != 0 or not top:
        detail = result.stderr.strip()
        message = f"The path is not in a Git work tree: {start}"
        if detail:
            message = f"{message} ({detail})"
        raise UsageError(message)
    root = _real_path(top, cwd)

    result = _run_git(cwd, "rev-parse", "--git-dir", "--git-common-dir")
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 2:
        raise DreamError(f"Cannot find the Git directory of {root}: {result.stderr.strip()}")
    git_dir = _real_path(lines[0], cwd)
    common_dir = _real_path(lines[1], cwd)

    # Exit code 1 and no output: the repository has no commit.
    result = _run_git(cwd, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    head = result.stdout.strip() if result.returncode == 0 else ""

    # Exit code 1: HEAD is detached.
    result = _run_git(cwd, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = result.stdout.strip() if result.returncode == 0 else ""

    # Git answers if a parent repository has this work tree as a submodule.
    # Only the answer (yes or no) is used. The parent path is not kept.
    result = _run_git(cwd, "rev-parse", "--show-superproject-working-tree")
    parent = result.stdout.strip()
    is_submodule = result.returncode == 0 and bool(parent) and not parent.startswith("--")

    return RepoIdentity(
        root=root,
        git_dir=git_dir,
        common_dir=common_dir,
        head=head,
        branch=branch,
        remotes=MappingProxyType(_read_remotes(cwd)),
        clone_id=_path_id(common_dir),
        worktree_id=_path_id(root),
        is_submodule=is_submodule,
    )
