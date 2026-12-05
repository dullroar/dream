"""Path and symlink checks. Call these functions before any read or write.

A relative path can come from a configuration file, from source text or from
model output. Such a path is data. It must not let the tool read or write a
file outside the root directory.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path, PurePath, PureWindowsPath
from typing import Generator, NamedTuple

from dream.errors import DreamError
from dream.redact import is_restricted_path

# The number of bytes that is_text_file examines for a NUL byte.
SNIFF_BYTES = 8192

# The default size limit of one text file.
DEFAULT_LIMIT_BYTES = 1024 * 1024

SKIPPED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        "vendor",
        ".tox",
        ".mypy_cache",
    }
)

# The reasons that walk_text_files reports.
REASON_SKIPPED_DIR = "skipped-directory"
REASON_SYMLINK_DIR = "symlink-directory"
REASON_SYMLINK_OUTSIDE = "symlink-outside-root"
REASON_NOT_REGULAR = "not-regular-file"
REASON_TOO_LARGE = "too-large"
REASON_BINARY = "binary"
REASON_UNREADABLE = "unreadable"
REASON_RESTRICTED = "restricted-name"

_SEPARATORS = re.compile(r"[\\/]")


class Skipped(NamedTuple):
    """A path that walk_text_files did not yield, and the reason."""

    path: str  # Relative to the root, with "/" separators.
    reason: str


def _real(path: str | os.PathLike[str]) -> str:
    return os.path.realpath(os.fspath(path))


def _is_inside(real_root: str, real_path: str) -> bool:
    """Return true when real_path is real_root or is below it. Both are real paths."""
    root = os.path.normcase(real_root)
    candidate = os.path.normcase(real_path)
    try:
        return os.path.commonpath([root, candidate]) == root
    except ValueError:
        # The paths are on different drives.
        return False


def _real_root(root: str | os.PathLike[str]) -> str:
    real_root = _real(root)
    if not os.path.isdir(real_root):
        raise DreamError(f"The root is not a directory: {root}")
    return real_root


def resolve_inside(root: str | os.PathLike[str], relative: str | PurePath) -> Path:
    """Return the real path of `relative` below `root`.

    Raise DreamError when the path is empty, is absolute, has a `..` part, or
    resolves outside `root` (for example through a symlink). The path does not
    have to exist. The check uses the rules of POSIX and of Windows on each
    platform, so that the result of a check is the same on each platform.
    """
    text = os.fspath(relative)
    if not isinstance(text, str) or text == "":
        raise DreamError("The path is empty or is not text.")
    if "\x00" in text:
        raise DreamError("The path contains a NUL character.")
    if text[0] in "/\\" or PureWindowsPath(text).anchor or os.path.isabs(text):
        raise DreamError(f"The path must be relative: {text}")
    if ".." in _SEPARATORS.split(text):
        raise DreamError(f"The path must not contain a '..' part: {text}")
    real_root = _real_root(root)
    real_path = _real(os.path.join(real_root, text))
    if not _is_inside(real_root, real_path):
        raise DreamError(f"The path resolves outside the root: {text}")
    return Path(real_path)


def _text_file_problem(path: str | os.PathLike[str], limit_bytes: int) -> str | None:
    """Return None for a text file in the limit, or the reason for the refusal."""
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):
            return REASON_NOT_REGULAR
        if info.st_size > limit_bytes:
            return REASON_TOO_LARGE
        with open(path, "rb") as handle:
            head = handle.read(SNIFF_BYTES)
    except FileNotFoundError:
        # For example, a symlink to a file that does not exist.
        return REASON_NOT_REGULAR
    except OSError:
        return REASON_UNREADABLE
    if b"\x00" in head:
        return REASON_BINARY
    return None


def is_text_file(path: str | os.PathLike[str], limit_bytes: int = DEFAULT_LIMIT_BYTES) -> bool:
    """Return true for a regular file that is text and is not larger than the limit.

    A file with a NUL byte in the first 8192 bytes is not text. A path that is
    not a regular file, or that the tool cannot read, is not a text file.
    """
    return _text_file_problem(path, limit_bytes) is None


def is_skipped_dir(name: str) -> bool:
    """Return true for a directory name that the tool never reads.

    The comparison ignores case, because some file systems ignore case.
    """
    return name.casefold() in SKIPPED_DIRS


def walk_text_files(
    root: str | os.PathLike[str],
    subdir: str | PurePath = ".",
    limit_bytes: int = DEFAULT_LIMIT_BYTES,
    skipped: list[Skipped] | None = None,
) -> Generator[Path, None, list[Skipped]]:
    """Yield the safe text files below `subdir` of `root`, in sorted order.

    Each yielded path is below the real path of `root`. The order is by the
    parts of the path, so it is the same on each run.

    The function does not yield these paths. It records each one as a
    `Skipped` entry with a reason:

    - a directory for which `is_skipped_dir` is true;
    - a symlink (or a junction) to a directory, which the function does not follow;
    - a symlink to a file outside `root`, or to a file in a skipped directory;
    - a path that is not a regular file, or that the tool cannot read;
    - a file whose name shows that it can hold secrets (`redact.is_restricted_path`),
      for example `.env`. The function does not open such a file;
    - a file that is larger than `limit_bytes`, or that is binary.

    To get the skipped paths, give a list as `skipped`. The function adds the
    entries to that list during the iteration. The same list is the return
    value of the generator. The list is complete when the iteration ends.

    The function yields nothing when `subdir` does not exist. It raises
    DreamError when `subdir` fails the checks of `resolve_inside`.
    """
    if skipped is None:
        skipped = []
    real_root = _real_root(root)
    start = str(resolve_inside(real_root, subdir))
    if os.path.isdir(start):
        yield from _walk(real_root, start, limit_bytes, skipped)
    return skipped


def _relative(real_root: str, path: str) -> str:
    return Path(os.path.relpath(path, real_root)).as_posix()


def _in_skipped_dir(real_root: str, real_path: str) -> bool:
    parts = Path(os.path.relpath(real_path, real_root)).parts
    return any(is_skipped_dir(part) for part in parts[:-1])


def _walk(real_root: str, directory: str, limit_bytes: int, skipped: list[Skipped]) -> Generator[Path, None, None]:
    try:
        with os.scandir(directory) as entries:
            names = sorted(entry.name for entry in entries)
    except OSError:
        skipped.append(Skipped(_relative(real_root, directory), REASON_UNREADABLE))
        return
    for name in names:
        path = os.path.join(directory, name)
        relative = _relative(real_root, path)
        real_path = _real(path)
        # `directory` is a real path. Thus a different real path shows a
        # symlink, a junction or a different type of redirection.
        is_link = os.path.islink(path) or os.path.normcase(real_path) != os.path.normcase(path)
        if os.path.isdir(path):
            if is_link:
                skipped.append(Skipped(relative, REASON_SYMLINK_DIR))
            elif is_skipped_dir(name):
                skipped.append(Skipped(relative, REASON_SKIPPED_DIR))
            else:
                yield from _walk(real_root, path, limit_bytes, skipped)
            continue
        if is_link:
            if not _is_inside(real_root, real_path):
                skipped.append(Skipped(relative, REASON_SYMLINK_OUTSIDE))
                continue
            if _in_skipped_dir(real_root, real_path):
                skipped.append(Skipped(relative, REASON_SKIPPED_DIR))
                continue
        # Do not open a file that can hold secrets, not even for the binary check.
        if is_restricted_path(name) or (is_link and is_restricted_path(real_path)):
            skipped.append(Skipped(relative, REASON_RESTRICTED))
            continue
        problem = _text_file_problem(path, limit_bytes)
        if problem is not None:
            skipped.append(Skipped(relative, problem))
            continue
        yield Path(path)
