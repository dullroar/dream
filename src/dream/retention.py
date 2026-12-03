"""Retention: delete the old local artifacts of finished runs, on request.

`purge()` deletes the run directories `state_dir()/runs/<run id>/` of finished runs that are
older than a limit. The default limit is `[retention] artifact_days` of the configuration.

Rules of this module:

- A run is finished when its state is a final state of `dream.engine`. A run in any other
  state is kept. This includes a run that waits for the review of the user.
- Only the run directory is deleted. The rows in the state database stay: the run, its
  phases, its requests, the decisions and the cost rows. They are small and have no raw content.
- The function deletes local files only. The data at the provider follows the retention
  rules of the provider.
- Nothing calls `purge()` automatically. Only the command `dream purge` calls it.
- The function holds the repository lock of a clone while it deletes the runs of that clone.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dream import engine, locks
from dream.config import Config, load_config
from dream.errors import DreamError, LockedError, UsageError
from dream.state import StateStore

LOCAL_ONLY_NOTICE = (
    "This command deletes local files only. "
    "The data at the provider follows the retention rules of the provider."
)
KEPT_NOTICE = "The decisions and the cost rows stay in the state database."


@dataclass(frozen=True)
class PurgeItem:
    """One run directory that the purge deleted, or would delete."""

    run_id: str
    clone_id: str
    state: str
    finished_at: str
    path: Path
    size_bytes: int

    def to_json(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "clone_id": self.clone_id,
            "state": self.state,
            "finished_at": self.finished_at,
            "path": str(self.path),
            "bytes": self.size_bytes,
        }


@dataclass(frozen=True)
class PurgeProblem:
    """One run directory that the purge did not delete, with the reason."""

    run_id: str
    reason: str
    locked: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"run_id": self.run_id, "reason": self.reason, "locked": self.locked}


@dataclass
class PurgeReport:
    """The result of one purge.

    With `dry_run`, `items` are the run directories that a purge would delete. Without it,
    `items` are the run directories that the purge deleted. `problems` are the old run
    directories that are still there.
    """

    older_than_days: int
    clone_id: str | None
    dry_run: bool
    cutoff: str
    items: list[PurgeItem] = field(default_factory=list)
    problems: list[PurgeProblem] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(item.size_bytes for item in self.items)

    def to_json(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "older_than_days": self.older_than_days,
            "clone_id": self.clone_id,
            "cutoff": self.cutoff,
            "deleted": [] if self.dry_run else [item.to_json() for item in self.items],
            "would_delete": [item.to_json() for item in self.items] if self.dry_run else [],
            "not_deleted": [problem.to_json() for problem in self.problems],
            "bytes": self.total_bytes,
            "notice": LOCAL_ONLY_NOTICE,
            "kept": KEPT_NOTICE,
        }

    def lines(self) -> list[str]:
        """The report as text lines for the user."""
        scope = "all repositories" if self.clone_id is None else "this repository"
        verb = "would delete" if self.dry_run else "deleted"
        count = len(self.items)
        noun = "run directory" if count == 1 else "run directories"
        lines = [
            f"Finished runs of {scope} that are older than {self.older_than_days} days: "
            f"{verb} {count} {noun} ({self.total_bytes} bytes)."
        ]
        for item in self.items:
            lines.append(f"  {verb}: {item.path} ({item.state}, finished {item.finished_at})")
        for problem in self.problems:
            lines.append(f"  not deleted: {problem.run_id}: {problem.reason}")
        if self.dry_run:
            lines.append("This is a dry run. Nothing was deleted.")
        lines.append(LOCAL_ONLY_NOTICE)
        lines.append(KEPT_NOTICE)
        return lines


def _check_days(older_than_days: Any) -> int:
    if isinstance(older_than_days, bool) or not isinstance(older_than_days, int) or older_than_days < 0:
        raise UsageError("the age limit of the purge must be a whole number of days, 0 or more")
    return older_than_days


def _parse_time(text: Any) -> datetime | None:
    """The time of a database column, or None when the text is not a time."""
    if not isinstance(text, str) or not text:
        return None
    try:
        time = datetime.fromisoformat(text)
    except ValueError:
        return None
    return time if time.tzinfo is not None else time.replace(tzinfo=timezone.utc)


def _size(directory: Path) -> int:
    """The number of bytes of the files below `directory`. It does not follow a symbolic link."""
    total = 0
    for root, _dirs, files in os.walk(directory):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def _candidates(
    store: StateStore, older_than_days: int, clone_id: str | None, now: datetime
) -> list[PurgeItem]:
    """The run directories of the finished runs that are older than the limit, oldest first."""
    cutoff = now - timedelta(days=older_than_days)
    base = engine.runs_dir()
    found = []
    for row in store.list_runs(clone_id):
        if row["state"] not in engine.FINAL_RUN_STATES:
            continue  # An unfinished run is kept.
        finished = _parse_time(row["finished_at"]) or _parse_time(row["updated_at"])
        if finished is None or finished > cutoff:
            continue
        try:
            path = engine.run_dir(row["run_id"])
        except DreamError:
            continue  # A run with such an identifier has no artifact directory.
        if path.parent != base or not (path.is_dir() or path.is_symlink()):
            continue
        found.append(
            PurgeItem(
                run_id=row["run_id"],
                clone_id=row["clone_id"],
                state=row["state"],
                finished_at=finished.isoformat(timespec="seconds"),
                path=path,
                size_bytes=0 if path.is_symlink() else _size(path),
            )
        )
    return found


def _delete(store: StateStore, item: PurgeItem) -> str | None:
    """Delete one run directory. Return None on success, or the reason of the failure."""
    row = store.get_run(item.run_id)
    if row is None or row["state"] not in engine.FINAL_RUN_STATES:
        return "the run is not finished"
    if item.path.is_symlink():
        return "the run directory is a symbolic link. Examine it and delete it yourself."
    try:
        shutil.rmtree(item.path)
    except OSError as exc:
        return f"cannot delete the run directory: {exc.strerror or exc}"
    return None


def purge(
    store: StateStore,
    older_than_days: int | None = None,
    clone_id: str | None = None,
    *,
    dry_run: bool = False,
    now: datetime | None = None,
    config: Config | None = None,
) -> PurgeReport:
    """Delete the run directories of the finished runs that are older than `older_than_days`.

    `older_than_days=None` uses `[retention] artifact_days` of `config` (default: the user
    configuration). `clone_id=None` selects the runs of all clones. With `dry_run`, the
    function deletes nothing and the report lists what a purge would delete.

    The database rows stay, with the decisions and the cost rows. An unfinished run is kept.
    """
    if older_than_days is None:
        older_than_days = (config or load_config()).retention.artifact_days
    older_than_days = _check_days(older_than_days)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    report = PurgeReport(
        older_than_days=older_than_days,
        clone_id=clone_id,
        dry_run=dry_run,
        cutoff=(now - timedelta(days=older_than_days)).isoformat(timespec="seconds"),
    )
    candidates = _candidates(store, older_than_days, clone_id, now)
    if dry_run:
        report.items = candidates
        return report
    by_clone: dict[str, list[PurgeItem]] = {}
    for item in candidates:
        by_clone.setdefault(item.clone_id, []).append(item)
    for clone, items in by_clone.items():
        try:
            with locks.repo_lock(clone):
                for item in items:
                    reason = _delete(store, item)
                    if reason is None:
                        report.items.append(item)
                    else:
                        report.problems.append(PurgeProblem(item.run_id, reason))
        except LockedError as exc:
            for item in items:
                if item not in report.items and all(p.run_id != item.run_id for p in report.problems):
                    report.problems.append(PurgeProblem(item.run_id, str(exc), locked=True))
    return report
