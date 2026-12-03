"""The source adapter for the GitHub Copilot sessions of one repository.

All knowledge of the Copilot storage format is in this module. The facts come
from the research record ``docs/research/harnesses.md`` (GitHub Copilot CLI
1.0.107). The session format is observed, not documented, so the adapter
checks each shape that it reads. It returns ``failed`` for a shape that it
does not know.

The adapter reads one store below ``<home>/.copilot``:

- ``session-state/<session-id>/workspace.yaml``: a flat map with the keys
  ``id``, ``cwd``, ``git_root``, ``branch`` and ``name``. ``git_root`` (or
  ``cwd`` when ``git_root`` is absent) is the only link to a directory.
- ``session-state/<session-id>/events.jsonl``: the session history (trust
  ``transcript``). Each line is a JSON object with ``type``, ``timestamp``,
  ``id``, ``parentId`` and ``data``. The types ``user.message`` and
  ``assistant.message`` hold the text in ``data.content``. The type
  ``tool.execution_start`` holds the tool name in ``data.toolName``.

The adapter does not read these stores:

- The Copilot memory (trust ``agent_memory``). It is on the GitHub servers,
  and the research record gives no supported interface to read it. Thus the
  adapter returns no memory record, each coverage report has the reason
  ``server-side memory not accessible``, and the status is never ``complete``.
- ``session-store.db``. It holds a subset of ``session-state/``. Thus the
  adapter opens no SQLite database.

A session belongs to the repository only by its real path. ``git_root`` must
be the work tree or a worktree of the same clone. ``cwd`` must be in that
work tree and not in a nested repository. The adapter never uses the
repository name, the branch name or a remote name. It excludes a session that
has no absolute path, a session that belongs to a different repository, and a
session whose ``git_root`` and ``cwd`` name more than one repository.

From a session, the adapter keeps the text of the user messages, the text of
the assistant messages and the tool names. The research record gives no shape
for a tool output and no shape for an item of ``data.toolRequests``, so the
adapter keeps neither. It does not guess.

The standard library has no YAML parser. This module reads only the flat
``key: value`` form of ``workspace.yaml`` that the research record gives.

The watermark is JSON text: a map from the session identifier to the size,
the modification time and the content hash of the file ``events.jsonl``. A
session that did not change is not returned again.

The adapter only reads. It opens each file for reading.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any

from dream.adapters.base import SourceAdapter, SourceContext
from dream.records import Coverage, Record
from dream.redact import redact
from dream.repo_identity import RepoIdentity

SOURCE_NAME = "copilot"
TRUST_MEMORY = "agent_memory"
TRUST_SESSION = "transcript"
WATERMARK_VERSION = 1

#: The name that this module gives to the shape that it knows.
SESSION_FORMAT = "session-state-1"

STORE_DIRECTORY = ".copilot"
SESSIONS_DIRECTORY = "session-state"
WORKSPACE_FILE = "workspace.yaml"
EVENTS_FILE = "events.jsonl"

#: The adapter cuts the text of one message after this number of characters.
MAX_MESSAGE_CHARS = 4000
#: The adapter does not keep a tool name that is longer than this.
MAX_TOOL_NAME_CHARS = 200
#: The adapter does not read an events file that is larger than this.
MAX_SESSION_BYTES = 64 * 1024 * 1024
#: The adapter does not read a workspace file that is larger than this.
MAX_WORKSPACE_BYTES = 64 * 1024
#: The largest number of Copilot versions in ``Coverage.format_version``.
MAX_VERSIONS_SHOWN = 5

CUT_MARK = "\n[cut]"

REASON_DISABLED = "the configuration turns this source off"
REASON_NO_HOME = "the home directory does not exist"
REASON_NO_STORE = "no Copilot store on this machine"
REASON_STORE_OUTSIDE = "the Copilot store is not below the home directory"
REASON_NO_SESSIONS = "no session store"
REASON_HISTORY_OFF = "the configuration turns the session history off"
REASON_SERVER_MEMORY = "server-side memory not accessible"

_TEXT_TYPES = {"user.message": "user", "assistant.message": "assistant"}
_TOOL_TYPE = "tool.execution_start"
_START_TYPE = "session.start"

_YAML_KEY = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*):(?:[ \t]+(.*))?$")
_YAML_NULLS = ("", "~", "null", "Null", "NULL")
#: A first character that starts a YAML value that this module does not read.
_YAML_COMPLEX_START = "|>[{&*!%@`"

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


def parse_watermark(text: str | None) -> dict[str, tuple[int, int, str]]:
    """Return the map from session identifier to (size, modification time, content hash).

    Return an empty map for ``None`` and for text that is not a watermark of
    this adapter. Then each session is new.
    """
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(data, dict) or data.get("version") != WATERMARK_VERSION:
        return {}
    sessions = data.get("sessions")
    if not isinstance(sessions, dict):
        return {}
    result: dict[str, tuple[int, int, str]] = {}
    for key, value in sessions.items():
        if not isinstance(value, list) or len(value) != 3:
            return {}
        size, modified, digest = value
        if not _is_count(size) or not _is_count(modified) or not isinstance(digest, str):
            return {}
        result[key] = (size, modified, digest)
    return result


def format_watermark(sessions: dict[str, tuple[int, int, str]]) -> str:
    """Return the watermark text of a map from session identifier to (size, modification time, content hash)."""
    data = {"version": WATERMARK_VERSION, "sessions": {key: list(value) for key, value in sessions.items()}}
    return json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def parse_workspace(text: str) -> dict[str, str | None] | None:
    """Return the top-level keys of a ``workspace.yaml`` text.

    The function reads only a flat map: one ``key: value`` on each line. The
    value is a plain scalar or a quoted scalar. An empty value and a YAML null
    give ``""``. A value that the function does not read (a nested map, a
    list, a block scalar) gives ``None``.

    Return ``None`` when the text is not a flat map: a top-level line that is
    not ``key: value``, or a key that occurs two times.
    """
    fields: dict[str, str | None] = {}
    last: str | None = None
    for line in text.lstrip("﻿").replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line[0] in " \t" or stripped == "-" or stripped.startswith("- "):
            # A line that continues the value of the key before it.
            if last is None:
                return None
            fields[last] = None
            continue
        if stripped in ("---", "..."):
            if fields:
                # A second document.
                return None
            continue
        match = _YAML_KEY.match(line.rstrip())
        if match is None or match.group(1) in fields:
            return None
        last = match.group(1)
        fields[last] = _yaml_scalar(match.group(2) or "")
    return fields


def _yaml_scalar(text: str) -> str | None:
    """Return the value of a YAML scalar on one line, or ``None`` for a value that this module does not read."""
    text = text.strip()
    if text.startswith("#"):
        return ""
    if text[:1] == '"':
        try:
            value = json.loads(text)
        except ValueError:
            return None
        return value if isinstance(value, str) else None
    if text[:1] == "'":
        if len(text) < 2 or not text.endswith("'") or "'" in text[1:-1].replace("''", ""):
            return None
        return text[1:-1].replace("''", "'")
    if text[:1] and text[0] in _YAML_COMPLEX_START:
        return None
    comment = re.search(r"[ \t]#", text)
    if comment is not None:
        text = text[: comment.start()].rstrip()
    return "" if text in _YAML_NULLS else text


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _key(path: str | os.PathLike[str]) -> str:
    """Return the real path in the form that the adapter compares."""
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _is_inside(real_root: str, real_path: str) -> bool:
    try:
        return os.path.commonpath([real_root, real_path]) == real_root
    except ValueError:
        # The paths are on different drives.
        return False


def _worktree_roots(repo: RepoIdentity) -> frozenset[str]:
    """Return the real paths of the work tree and of the other worktrees of the same clone.

    Git gives the list. The adapter runs Git only in the work tree of the
    target repository. If Git does not answer, or if its answer does not
    contain the work tree, the result has the work tree only.
    """
    own = _key(repo.root)
    env = dict(os.environ)
    for name in _GIT_LOCATION_VARIABLES:
        env.pop(name, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        result = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=str(repo.root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="surrogateescape",
            check=False,
        )
    except (OSError, ValueError):
        return frozenset({own})
    if result.returncode != 0:
        return frozenset({own})
    listed: set[str] = set()
    for block in result.stdout.replace("\r\n", "\n").split("\n\n"):
        lines = block.strip("\n").split("\n")
        if not lines[0].startswith("worktree ") or "bare" in lines[1:]:
            continue
        try:
            listed.add(_key(lines[0][len("worktree ") :]))
        except (OSError, ValueError):
            continue
    if own not in listed:
        return frozenset({own})
    return frozenset(listed)


def _is_root(path_text: str, roots: frozenset[str]) -> bool:
    """Return true when the path is absolute and its real path is one of the roots."""
    if not os.path.isabs(path_text):
        return False
    try:
        return _key(path_text) in roots
    except (OSError, ValueError):
        return False


def _belongs(path_text: str, roots: frozenset[str]) -> bool:
    """Return true when the path is in the target repository.

    The path must be absolute. Its real path must be one of the roots, or the
    nearest directory above it that holds a ``.git`` entry must be one of the
    roots. Thus a path in a nested repository or in a submodule does not
    belong to the target repository.
    """
    if not path_text or not os.path.isabs(path_text):
        return False
    try:
        current = os.path.realpath(path_text)
    except (OSError, ValueError):
        return False
    while True:
        if os.path.normcase(current) in roots:
            return True
        try:
            if os.path.lexists(os.path.join(current, ".git")):
                return False
        except (OSError, ValueError):
            return False
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


def _matches(fields: dict[str, str | None], roots: frozenset[str]) -> bool:
    """Return true when the workspace file names the target repository and no other repository."""
    git_root = fields.get("git_root", "")
    cwd = fields.get("cwd", "")
    if git_root is None or cwd is None:
        # A value that this module does not read.
        return False
    if git_root:
        if not _is_root(git_root, roots):
            return False
        # A ``cwd`` in a different repository makes the session ambiguous.
        return not cwd or _belongs(cwd, roots)
    return _belongs(cwd, roots)


def _clean(text: str) -> str:
    """Remove the secrets, then cut a long text."""
    clean, _findings = redact(text)
    if len(clean) > MAX_MESSAGE_CHARS:
        clean = clean[:MAX_MESSAGE_CHARS] + CUT_MARK
    return clean


def _load_line(line: bytes) -> Any:
    """Return the JSON value of one line. Raise ``ValueError`` for a bad line."""
    return json.loads(line.decode("utf-8"))


@dataclass
class _Result:
    """The counts and the records of the session store."""

    records: list[Record] = field(default_factory=list)
    found: int = 0
    read: int = 0
    excluded: int = 0
    known: int = 0
    unknown_format: int = 0
    bad_files: int = 0
    bad_records: int = 0
    unread: int = 0
    versions: set[str] = field(default_factory=set)
    sessions: dict[str, tuple[int, int, str]] = field(default_factory=dict)


class CopilotAdapter(SourceAdapter):
    """Read the Copilot sessions that belong to the target repository."""

    name = SOURCE_NAME

    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        if not context.config.sources.copilot:
            return self._stop(context, "disabled", REASON_DISABLED)
        try:
            real_home = _key(context.home)
            if not os.path.isdir(real_home):
                return self._stop(context, "unavailable", REASON_NO_HOME)
            store = os.path.join(real_home, STORE_DIRECTORY)
            if not os.path.isdir(store):
                return self._stop(context, "unavailable", REASON_NO_STORE)
            if not _is_inside(real_home, _key(store)):
                return self._stop(context, "failed", REASON_STORE_OUTSIDE)
            directory = os.path.join(store, SESSIONS_DIRECTORY)
            if not os.path.isdir(directory):
                return self._stop(context, "unavailable", f"{REASON_NO_SESSIONS}; {REASON_SERVER_MEMORY}")
            if not _is_inside(real_home, _key(directory)):
                return self._stop(context, "failed", REASON_STORE_OUTSIDE)
            if not context.config.repository.include_session_history:
                # The session history is the only store that the adapter can read.
                return self._stop(context, "disabled", f"{REASON_HISTORY_OFF}; {REASON_SERVER_MEMORY}")
            names = sorted(os.listdir(directory))
        except (OSError, ValueError) as error:
            return self._stop(context, "failed", f"cannot read the Copilot store: {type(error).__name__}")

        roots = _worktree_roots(context.repo)
        earlier = parse_watermark(context.watermark)

        result = _Result()
        for name in names:
            path = os.path.join(directory, name)
            try:
                if not os.path.isdir(path):
                    continue
                result.found += 1
                if not _is_inside(real_home, _key(path)):
                    result.unread += 1
                    continue
                self._read_session(context, real_home, path, name, roots, earlier, result)
            except (OSError, ValueError):
                result.unread += 1

        # A format that the adapter does not know: stop. Do not guess.
        if result.unknown_format and not result.known:
            return self._stop(
                context,
                "failed",
                f"{result.unknown_format} sessions have a format that the adapter does not know",
            )

        problems: list[str] = []
        if result.unknown_format:
            problems.append(f"{result.unknown_format} sessions with a format that is not known were not read")
        if result.bad_files:
            problems.append(f"{result.bad_files} sessions with a bad file were not read")
        if result.bad_records:
            problems.append(f"{result.bad_records} bad records in the session files")
        if result.unread:
            problems.append(f"{result.unread} sessions were not read")
        # The adapter did not read the memory. Thus the status is never ``complete``.
        problems.append(REASON_SERVER_MEMORY)

        format_version = ""
        if result.known:
            shown = ", ".join(sorted(result.versions)[-MAX_VERSIONS_SHOWN:])
            format_version = f"{SESSION_FORMAT} (copilot {shown})" if shown else SESSION_FORMAT

        coverage = Coverage(
            source=self.name,
            status="partial",
            reason="; ".join(problems),
            found=result.found,
            read=result.read,
            excluded=result.excluded,
            format_version=format_version,
        )

        watermark = context.watermark
        if context.watermark is None or result.sessions != earlier:
            watermark = format_watermark(result.sessions)
        return result.records, coverage, watermark

    def _stop(self, context: SourceContext, status: str, reason: str) -> tuple[list[Record], Coverage, str | None]:
        return [], Coverage(source=self.name, status=status, reason=reason), context.watermark

    def _read_session(
        self,
        context: SourceContext,
        real_home: str,
        directory: str,
        name: str,
        roots: frozenset[str],
        earlier: dict[str, tuple[int, int, str]],
        result: _Result,
    ) -> None:
        workspace = os.path.join(directory, WORKSPACE_FILE)
        if not os.path.isfile(workspace):
            result.unknown_format += 1
            return
        if not _is_inside(real_home, _key(workspace)):
            result.unread += 1
            return
        with open(workspace, "rb") as handle:
            data = handle.read(MAX_WORKSPACE_BYTES + 1)
        if len(data) > MAX_WORKSPACE_BYTES:
            result.unread += 1
            return
        try:
            text = data.decode("utf-8")
        except ValueError:
            result.bad_files += 1
            return
        fields = parse_workspace(text)
        if fields is None or not fields.get("id"):
            result.unknown_format += 1
            return
        session_id = fields["id"]
        if session_id != name:
            # The identifier does not agree with the directory name. The adapter cannot tell which one is correct.
            result.bad_files += 1
            return

        # No path, or the path of a different repository: leave the session out.
        if not _matches(fields, roots):
            result.known += 1
            result.excluded += 1
            return

        events = os.path.join(directory, EVENTS_FILE)
        if not os.path.lexists(events):
            # A session with no event.
            result.known += 1
            result.read += 1
            return
        old = earlier.get(session_id)
        if not os.path.isfile(events) or not _is_inside(real_home, _key(events)):
            if old is not None:
                result.sessions[session_id] = old
            result.known += 1
            result.unread += 1
            return
        with open(events, "rb") as handle:
            status = os.fstat(handle.fileno())
            size, modified = status.st_size, status.st_mtime_ns
            if old is not None and old[0] == size and old[1] == modified:
                result.sessions[session_id] = old
                result.known += 1
                result.read += 1
                return
            if size > MAX_SESSION_BYTES:
                if old is not None:
                    result.sessions[session_id] = old
                result.known += 1
                result.unread += 1
                return
            content = handle.read(MAX_SESSION_BYTES + 1)

        digest = hashlib.sha256(content).hexdigest()
        if old is not None and old[2] == digest:
            result.sessions[session_id] = (size, modified, digest)
            result.known += 1
            result.read += 1
            return

        records: list[Record] = []
        bad = 0
        first = True
        for number, line in enumerate(content.split(b"\n"), start=1):
            if not line.strip():
                continue
            try:
                item = _load_line(line)
            except ValueError:
                if first:
                    result.bad_files += 1
                    return
                bad += 1
                continue
            good = isinstance(item, dict) and isinstance(item.get("type"), str)
            if first and not good:
                result.unknown_format += 1
                return
            first = False
            if not good:
                bad += 1
                continue
            kind = item["type"]
            if kind not in _TEXT_TYPES and kind not in (_TOOL_TYPE, _START_TYPE):
                continue
            body = item.get("data")
            if not isinstance(body, dict):
                bad += 1
                continue
            if kind == _START_TYPE:
                version = body.get("copilotVersion")
                if isinstance(version, str) and version and len(version) <= 40:
                    result.versions.add(version)
                continue
            if kind == _TOOL_TYPE:
                value = body.get("toolName")
                if not isinstance(value, str) or not value.strip() or len(value) > MAX_TOOL_NAME_CHARS:
                    bad += 1
                    continue
                label = "tool"
            else:
                value = body.get("content")
                if value is None:
                    continue
                if not isinstance(value, str):
                    bad += 1
                    continue
                if not value.strip():
                    continue
                label = _TEXT_TYPES[kind]
            moment = item.get("timestamp")
            records.append(
                Record.create(
                    source=self.name,
                    trust=TRUST_SESSION,
                    clone_id=context.repo.clone_id,
                    locator=session_id,
                    start=number,
                    end=number,
                    timestamp=moment if isinstance(moment, str) and len(moment) <= 40 else "",
                    content=_clean(f"{label}: {value}"),
                )
            )
        result.records.extend(records)
        result.bad_records += bad
        result.sessions[session_id] = (size, modified, digest)
        result.known += 1
        result.read += 1


ADAPTER = CopilotAdapter()
