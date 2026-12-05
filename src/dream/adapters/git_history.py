"""Read the Git history of the repository since the last dream.

The watermark is a commit hash. The adapter reads the commits from the
watermark to HEAD. With no watermark, it reads the last N commits. One commit
gives one record. The record has the hash, the date, the subject and the paths
that the commit added, changed, renamed or deleted. It does not have the
author name or the author email.

The adapter only reads. It runs ``git`` with a list of arguments and no shell.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from dream.adapters.base import SourceAdapter, SourceContext
from dream.records import Coverage, Record

#: The number of commits to read when the configuration gives no limit.
DEFAULT_COMMIT_LIMIT = 200

#: The name of the limit in the ``limits`` section of the configuration.
LIMIT_KEY = "max_git_commits"

_COMMIT_MARK = "\x1e"
_FIELD_MARK = "\x1f"
_LOG_FORMAT = "--format=%x1e%H%x1f%ct%x1f%s"
_HASH = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")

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


class _GitFailure(Exception):
    """Git did not run, or a Git command that must pass did not pass."""


def _run_git(root: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    for name in _GIT_LOCATION_VARIABLES:
        env.pop(name, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="surrogateescape",
            check=False,
        )
    except OSError as exc:
        raise _GitFailure(f"cannot run git: {exc.strerror or exc}") from exc


def _must(result: subprocess.CompletedProcess, action: str) -> str:
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()
        raise _GitFailure(f"cannot {action}" + (f": {detail[0]}" if detail else ""))
    return result.stdout


def _utc_time(seconds: str) -> str:
    try:
        moment = datetime.fromtimestamp(int(seconds), tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return ""
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_log(output: str) -> list[dict[str, Any]]:
    """Change the output of ``git log -z --name-status`` into one dictionary for each commit.

    The items are separated by NUL. An item in the position of a status is a
    commit header if it starts with the commit mark. Thus a subject or a path
    with a special character cannot look like a commit.
    """
    commits: list[dict[str, Any]] = []
    tokens = output.split("\0")
    index = 0
    while index < len(tokens):
        token = tokens[index].lstrip("\n")
        index += 1
        if not token:
            continue
        if token.startswith(_COMMIT_MARK):
            parts = token[1:].split(_FIELD_MARK, 2)
            parts += [""] * (3 - len(parts))
            commits.append(
                {
                    "commit": parts[0],
                    "date": _utc_time(parts[1]),
                    "subject": parts[2],
                    "added": [],
                    "changed": [],
                    "renamed": [],
                    "deleted": [],
                }
            )
            continue
        if not commits:
            continue
        status = token[0]
        count = 2 if status in "RC" else 1
        paths = tokens[index : index + count]
        index += count
        if len(paths) < count:
            break
        commit = commits[-1]
        if status == "R":
            commit["renamed"].append({"from": paths[0], "to": paths[1]})
        elif status == "C":
            commit["added"].append(paths[1])
        elif status == "A":
            commit["added"].append(paths[0])
        elif status == "D":
            commit["deleted"].append(paths[0])
        else:
            commit["changed"].append(paths[0])
    return commits


def _content(commit: dict[str, Any]) -> str:
    return json.dumps(commit, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def deleted_and_renamed(records: Iterable[Record]) -> list[str]:
    """Return the paths that no longer exist, in sorted order.

    A path is in the result if a commit deleted it or renamed it to a
    different name, and no later commit made it again. The records must be in
    the order that ``collect`` returns: the oldest commit first. A record
    that is not from this adapter is ignored.
    """
    gone: set[str] = set()
    for record in records:
        if record.source != GitHistoryAdapter.name:
            continue
        try:
            commit = json.loads(record.content)
        except ValueError:
            continue
        if not isinstance(commit, dict):
            continue
        renamed = [item for item in commit.get("renamed", []) if isinstance(item, dict)]
        gone.update(path for path in commit.get("deleted", []) if isinstance(path, str))
        gone.update(item["from"] for item in renamed if isinstance(item.get("from"), str))
        back = list(commit.get("added", [])) + list(commit.get("changed", []))
        back += [item.get("to") for item in renamed]
        gone.difference_update(path for path in back if isinstance(path, str))
    return sorted(gone)


class GitHistoryAdapter(SourceAdapter):
    """Read the commits since the watermark, or the last N commits."""

    name = "git_history"

    def __init__(self, commit_limit: int | None = None) -> None:
        #: A limit that replaces the limit of the configuration, or ``None``.
        self.commit_limit = commit_limit

    def _limit(self, context: SourceContext) -> int:
        value = self.commit_limit
        if value is None:
            value = getattr(getattr(context.config, "limits", None), LIMIT_KEY, DEFAULT_COMMIT_LIMIT)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            return DEFAULT_COMMIT_LIMIT
        return value

    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        sources = getattr(context.config, "sources", None)
        if sources is not None and not getattr(sources, "git", True):
            coverage = Coverage(source=self.name, status="disabled", reason="the configuration turns the source off")
            return [], coverage, context.watermark
        try:
            return self._collect(context)
        except _GitFailure as failure:
            return [], Coverage(source=self.name, status="failed", reason=str(failure)), context.watermark

    def _collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        root = context.repo.root
        result = _run_git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
        head = result.stdout.strip()
        if result.returncode != 0 or not _HASH.match(head):
            # The repository has no commit.
            return [], Coverage(source=self.name, status="complete"), context.watermark

        limit = self._limit(context)
        watermark = context.watermark
        reason = ""
        revision = "HEAD"
        if watermark:
            problem = self._watermark_problem(root, watermark)
            if problem:
                reason = f"{problem}. The adapter read the last commits only."
            else:
                revision = f"{watermark}..HEAD"

        found = int(_must(_run_git(root, "rev-list", "--count", revision, "--"), "count the commits").strip() or 0)
        output = _must(
            _run_git(
                root,
                "-c",
                "log.showSignature=false",
                "log",
                "-z",
                "--no-color",
                "--name-status",
                "-M",
                "--reverse",
                "-n",
                str(limit),
                _LOG_FORMAT,
                revision,
                "--",
            ),
            "read the Git history",
        )
        records = [
            Record.create(
                source=self.name,
                trust="implementation",
                clone_id=context.repo.clone_id,
                locator=commit["commit"],
                timestamp=commit["date"],
                content=_content(commit),
            )
            for commit in _parse_log(output)
        ]

        status = "complete"
        excluded = 0
        if reason:
            status = "partial"
        elif found > len(records):
            if revision == "HEAD":
                # No watermark: the limit is the usual operation. The older commits are left out on purpose.
                excluded = found - len(records)
            else:
                status = "partial"
                reason = f"There are {found} commits after the watermark. The limit is {limit}."
        coverage = Coverage(
            source=self.name, status=status, reason=reason, found=found, read=len(records), excluded=excluded
        )
        return records, coverage, head

    @staticmethod
    def _watermark_problem(root: Path, watermark: str) -> str:
        """Return an empty string if the watermark is a commit in the history of HEAD, or the problem."""
        if not _HASH.match(watermark):
            return "The watermark is not a commit hash"
        if _run_git(root, "cat-file", "-e", f"{watermark}^{{commit}}").returncode != 0:
            return "The watermark commit does not exist (the history was possibly rewritten)"
        if _run_git(root, "merge-base", "--is-ancestor", watermark, "HEAD").returncode != 0:
            return "The watermark commit is not in the history of HEAD (the history was possibly rewritten)"
        return ""


ADAPTER = GitHistoryAdapter()
