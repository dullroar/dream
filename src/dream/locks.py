"""Repository lock and collect lock.

A lock is an operating system lock on an open file in ``state_dir()/locks/``.
The existence of the file is not the lock. The operating system releases the lock
when the process stops, so a stopped process never leaves a stale lock.
The functions do not wait: if another holder has the lock, they raise LockedError at once.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from dream import userdirs
from dream.errors import DreamError, LockedError

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def locks_dir() -> Path:
    """Directory of the lock files."""
    return userdirs.state_dir() / "locks"


def repo_lock_path(clone_id: str) -> Path:
    """Path of the lock file of one repository clone."""
    if not isinstance(clone_id, str) or not _SAFE_ID.fullmatch(clone_id):
        raise DreamError("The clone identifier is not valid for a lock name.")
    return locks_dir() / f"repo-{clone_id}.lock"


def collect_lock_path() -> Path:
    """Path of the lock file for collection."""
    return locks_dir() / "collect.lock"


def _try_lock(fd: int) -> bool:
    """Take an exclusive lock on the open file. Return False if another holder has it."""
    try:
        if os.name == "nt":
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass  # The close of the file releases the lock in all cases.


@contextmanager
def _hold(path: Path, busy_message: str) -> Iterator[Path]:
    userdirs.ensure_private(userdirs.state_dir())
    userdirs.ensure_private(path.parent)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOINHERIT", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise DreamError(f"Cannot open the lock file {path.name}: {exc.strerror or exc}") from exc
    try:
        if not _try_lock(fd):
            raise LockedError(busy_message)
        try:
            yield path
        finally:
            _unlock(fd)
    finally:
        # Do not delete the file. A delete can let two processes lock two different files.
        os.close(fd)


@contextmanager
def repo_lock(clone_id: str) -> Iterator[Path]:
    """Hold the lock of one repository clone. Raise LockedError if another holder has it."""
    path = repo_lock_path(clone_id)
    with _hold(path, "Another dream process works on this repository. Try again later.") as held:
        yield held


@contextmanager
def collect_lock() -> Iterator[Path]:
    """Hold the lock for collection. Raise LockedError if another holder has it."""
    with _hold(collect_lock_path(), "Another dream process collects results. Try again later.") as held:
        yield held
