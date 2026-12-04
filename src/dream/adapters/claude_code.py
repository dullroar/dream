"""The source adapter for the Claude Code stores of one repository.

All knowledge of the Claude Code storage format is in this module. The facts
come from the research record ``docs/research/harnesses.md`` (Claude Code
2.1.333, observed). The format is not a documented interface. The adapter
checks the shape of each record that it uses. For a shape that it does not
know, it returns ``failed`` and no records. It does not guess.

The stores, below ``context.home`` only:

- Project memory: ``.claude/projects/<project>/memory/*.md``. One file gives
  one record with the trust ``agent_memory``.
- Session history: ``.claude/projects/<project>/<session>.jsonl``. One
  ``user`` or ``assistant`` line gives one record with the trust
  ``transcript``. The adapter ignores all other line types.

How a session maps to the repository: each ``cwd`` value of the session must
be the real path of a work tree of the same clone, or a directory below it
that is not in a different repository. The adapter never uses the repository
name, the remote name or the name of the project directory for a session. A
session with no ``cwd`` is excluded. A session with a ``cwd`` in the clone and
a ``cwd`` outside it is ambiguous and is excluded.

How a memory directory maps to the repository: the name of the project
directory loses information, so the sessions in the same directory confirm
the match. If the directory has sessions of this clone and of a different
location, the memory is ambiguous and is excluded. If the directory has no
session with a path, the adapter accepts an equal directory name and reports
that the match is not exact.

From a session, the adapter keeps the user text, the assistant text and the
tool names. It does not keep tool input. It does not keep tool output, because
the research record does not give the fields of a ``tool_result`` block. The
adapter applies ``redact.redact`` to each content.

The watermark is JSON text: a map from the session identifier to the size,
the modification time and the content hash of the session file. ``collect``
returns all memory records, and the records of the sessions that are new or
changed against the watermark.

Limits: the adapter does not read a memory directory that the settings
``autoMemoryDirectory`` or ``CLAUDE_CODE_PROJECT_DIR_NAME`` moved. It does not
read the directory ``<session>/`` beside a session file.

The adapter is read-only. It opens files for reading only.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dream import pathsafe, redact
from dream.adapters.base import SourceAdapter, SourceContext
from dream.errors import DreamError
from dream.records import Coverage, Record

SOURCE_NAME = "claude_code"
TRUST_MEMORY = "agent_memory"
TRUST_SESSION = "transcript"
WATERMARK_VERSION = 1

#: The name that this module gives to the shape that it knows.
FORMAT_VERSION = "projects-jsonl-observed-2.1.333"
FORMAT_UNKNOWN = "unknown"

STORE_PATH = ".claude/projects"
MEMORY_DIRECTORY = "memory"
SESSION_SUFFIX = ".jsonl"
MEMORY_SUFFIX = ".md"
MEMORY_LOCATOR_PREFIX = "agent-memory/"

REASON_DISABLED = "the configuration turns this source off"
REASON_NO_STORE = "no Claude Code project store in the home directory"
REASON_OUTSIDE_HOME = "the Claude Code project store is not below the home directory"
REASON_NOT_DIRECTORY = "the Claude Code project store is not a directory"
REASON_SESSIONS_OFF = "the configuration turns the session history off"

_MESSAGE_TYPES = ("user", "assistant")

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


def project_directory_name(path: str | os.PathLike[str]) -> str:
    """Return the name of the project directory of an absolute path (observed).

    Each ``/`` and each ``.`` becomes ``-``. On Windows, replace the drive
    colon and backslashes too. The name alone never proves a match.
    """
    name = os.fspath(path).replace("/", "-").replace(".", "-")
    if os.name == "nt":
        name = name.replace(":", "-").replace("\\", "-")
    return name


def parse_watermark(text: str | None) -> dict[str, tuple[int, int, str]]:
    """Return the map from session identifier to (size, modification time, hash).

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
        size, mtime, digest = value
        if not _is_int(size) or not _is_int(mtime) or not isinstance(digest, str):
            return {}
        result[key] = (size, mtime, digest)
    return result


def format_watermark(sessions: dict[str, tuple[int, int, str]]) -> str:
    """Return the watermark text of a map from session identifier to (size, time, hash)."""
    data = {"version": WATERMARK_VERSION, "sessions": {key: list(value) for key, value in sessions.items()}}
    return json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass
class _Session:
    """What the adapter read from one session file."""

    size: int = 0
    mtime_ns: int = 0
    digest: str = ""
    cwds: set[str] = field(default_factory=set)
    # Each message is (line number, timestamp, content before redaction).
    messages: list[tuple[int, str, str]] = field(default_factory=list)
    malformed: int = 0
    format_problem: str = ""
    unreadable: bool = False


def _block_text(block: Any) -> tuple[str, str]:
    """Return (text to keep, format problem) for one content block."""
    if not isinstance(block, dict) or not isinstance(block.get("type"), str):
        return "", "a content block has no type"
    kind = block["type"]
    if kind == "text":
        if not isinstance(block.get("text"), str):
            return "", "a text block has no text"
        return block["text"], ""
    if kind == "tool_use":
        if not isinstance(block.get("name"), str):
            return "", "a tool_use block has no name"
        return f"[tool: {block['name']}]", ""
    # A tool_result block and each other block type: the adapter keeps nothing.
    return "", ""


def _message_text(record: dict[str, Any]) -> tuple[str, str]:
    """Return (content, format problem) for one ``user`` or ``assistant`` record."""
    message = record.get("message")
    if not isinstance(message, dict):
        return "", "a message record has no message object"
    content = message.get("content")
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        parts = []
        for block in content:
            text, problem = _block_text(block)
            if problem:
                return "", problem
            parts.append(text)
    else:
        return "", "a message has content that is not text and not a list"
    body = "\n".join(part for part in parts if part.strip())
    if not body:
        return "", ""
    return f"{record['type']}: {body}", ""


def _read_session(path: str) -> _Session:
    """Read one session file. The function never raises for bad data."""
    session = _Session()
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            info = os.fstat(handle.fileno())
            session.mtime_ns = info.st_mtime_ns
            for number, raw in enumerate(handle, start=1):
                digest.update(raw)
                session.size += len(raw)
                if not raw.strip():
                    continue
                try:
                    record = json.loads(raw.decode("utf-8"))
                except (ValueError, RecursionError):
                    session.malformed += 1
                    continue
                if not isinstance(record, dict) or not isinstance(record.get("type"), str):
                    session.format_problem = session.format_problem or "a line is not an object with a type"
                    continue
                if record["type"] not in _MESSAGE_TYPES:
                    continue
                cwd = record.get("cwd")
                if isinstance(cwd, str) and cwd and "\x00" not in cwd and os.path.isabs(cwd):
                    session.cwds.add(cwd)
                text, problem = _message_text(record)
                if problem:
                    session.format_problem = session.format_problem or problem
                    continue
                if text:
                    timestamp = record.get("timestamp")
                    session.messages.append((number, timestamp if isinstance(timestamp, str) else "", text))
    except OSError:
        session.unreadable = True
    session.digest = digest.hexdigest()
    return session


def _worktree_roots(context: SourceContext) -> set[str]:
    """Return the real paths of the work trees of the clone, in the form for a comparison."""
    roots = {os.path.realpath(context.repo.root)}
    env = dict(os.environ)
    for name in _GIT_LOCATION_VARIABLES:
        env.pop(name, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        result = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            cwd=str(context.repo.root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="surrogateescape",
            check=False,
        )
    except OSError:
        return roots
    if result.returncode != 0:
        return roots
    bare = set()
    last = ""
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            last = os.path.realpath(line[len("worktree ") :])
            roots.add(last)
        elif line == "bare" and last:
            bare.add(last)
    # The entry of a bare repository is the Git directory. It is not a work tree.
    return roots - bare


class _Matcher:
    """Decide if a ``cwd`` value is in a work tree of the clone."""

    def __init__(self, roots: set[str]) -> None:
        self.roots = roots
        self._keys = {os.path.normcase(root) for root in roots}
        self._cache: dict[str, bool] = {}

    def in_clone(self, cwd: str) -> bool:
        if cwd not in self._cache:
            self._cache[cwd] = self._check(cwd)
        return self._cache[cwd]

    def _check(self, cwd: str) -> bool:
        try:
            path = os.path.realpath(cwd)
            while True:
                if os.path.normcase(path) in self._keys:
                    return True
                # A different repository, a submodule or a work tree of a different clone.
                if os.path.lexists(os.path.join(path, ".git")):
                    return False
                parent = os.path.dirname(path)
                if parent == path:
                    return False
                path = parent
        except (OSError, ValueError):
            return False


def _is_plain(path: str, want_directory: bool) -> bool:
    """Return true for a directory or a regular file that is not a link."""
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return False
    if os.path.normcase(os.path.realpath(path)) != os.path.normcase(path):
        return False
    return stat.S_ISDIR(mode) if want_directory else stat.S_ISREG(mode)


def _names(directory: str) -> list[str] | None:
    try:
        with os.scandir(directory) as entries:
            return sorted(entry.name for entry in entries)
    except OSError:
        return None


def _unique(key: str, used: set[str], salt: str) -> str:
    """Return ``key``, or ``key`` with a short hash of ``salt`` when ``key`` is in use."""
    if key in used:
        key = f"{key}@{hashlib.sha256(salt.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}"
    used.add(key)
    return key


@dataclass
class _Totals:
    found: int = 0
    read: int = 0
    excluded: int = 0
    unread: int = 0
    malformed: int = 0
    notes: list[str] = field(default_factory=list)

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)


class ClaudeCodeAdapter(SourceAdapter):
    """Read the Claude Code memories and sessions of one repository."""

    name = SOURCE_NAME

    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        if not context.config.sources.claude_code:
            return [], Coverage(source=self.name, status="disabled", reason=REASON_DISABLED), context.watermark

        home = os.path.realpath(context.home)
        store_link = os.path.join(home, *STORE_PATH.split("/"))
        if not os.path.lexists(store_link):
            return self._stop(context, "unavailable", REASON_NO_STORE)
        try:
            store = str(pathsafe.resolve_inside(home, STORE_PATH))
        except DreamError:
            return self._stop(context, "unavailable", REASON_OUTSIDE_HOME)
        if not os.path.isdir(store):
            return self._stop(context, "failed", REASON_NOT_DIRECTORY, FORMAT_UNKNOWN)
        projects = _names(store)
        if projects is None:
            return self._stop(context, "failed", "cannot read the Claude Code project store", FORMAT_UNKNOWN)

        with_sessions = context.config.repository.include_session_history
        matcher = _Matcher(_worktree_roots(context))
        name_matches = {project_directory_name(root) for root in matcher.roots}
        earlier = parse_watermark(context.watermark)
        current: dict[str, tuple[int, int, str]] = {}
        seen_ids: set[str] = set()
        kept_ids: set[str] = set()
        used_locators: set[str] = set()
        totals = _Totals()
        memory_records: list[Record] = []
        session_records: list[Record] = []

        for project in projects:
            directory = os.path.join(store, project)
            if not _is_plain(directory, want_directory=True):
                continue
            names = _names(directory)
            if names is None:
                continue
            in_clone = 0
            elsewhere = 0
            for name in names:
                if not name.endswith(SESSION_SUFFIX):
                    continue
                path = os.path.join(directory, name)
                if not _is_plain(path, want_directory=False):
                    continue
                session = _read_session(path)
                matches = {cwd for cwd in session.cwds if matcher.in_clone(cwd)}
                if session.cwds and not matches:
                    # The session belongs to a different location. It is not an item of this source.
                    elsewhere += 1
                    continue
                if session.format_problem:
                    return self._stop(
                        context,
                        "failed",
                        f"unknown session format: {session.format_problem}",
                        FORMAT_UNKNOWN,
                    )
                ambiguous = bool(session.cwds) and matches != session.cwds
                if session.cwds and not ambiguous:
                    in_clone += 1
                if not with_sessions:
                    continue
                totals.found += 1
                totals.malformed += session.malformed
                if session.unreadable:
                    # The adapter cannot tell if the session is of this clone. Keep its earlier entry.
                    totals.unread += 1
                    kept_ids.add(name[: -len(SESSION_SUFFIX)])
                    continue
                if not session.cwds:
                    totals.excluded += 1
                    totals.note("sessions with no path are excluded")
                    continue
                if ambiguous:
                    totals.excluded += 1
                    totals.note("sessions with paths in more than one location are excluded")
                    continue
                session_id = _unique(name[: -len(SESSION_SUFFIX)], seen_ids, project)
                totals.read += 1
                entry = (session.size, session.mtime_ns, session.digest)
                current[session_id] = entry
                before = earlier.get(session_id)
                if before is not None and before[2] == session.digest:
                    continue
                for number, timestamp, text in session.messages:
                    session_records.append(
                        Record.create(
                            source=self.name,
                            trust=TRUST_SESSION,
                            clone_id=context.repo.clone_id,
                            locator=session_id,
                            content=redact.redact(text)[0],
                            start=number,
                            end=number,
                            timestamp=timestamp,
                        )
                    )

            if MEMORY_DIRECTORY not in names:
                continue
            memory = os.path.join(directory, MEMORY_DIRECTORY)
            if not _is_plain(memory, want_directory=True):
                continue
            if in_clone and elsewhere:
                # The directory name is the same for this clone and for a different location.
                files = _names(memory) or []
                totals.found += len(files)
                totals.excluded += len(files)
                totals.note("a memory directory that a different location also uses is excluded")
                continue
            if not in_clone:
                if elsewhere or project not in name_matches:
                    continue
                totals.note("a memory directory matched by its name only; the match is not exact")
            self._read_memory(context, memory, project, used_locators, totals, memory_records)

        if with_sessions:
            for session_id in kept_ids:
                if session_id in earlier and session_id not in current:
                    current[session_id] = earlier[session_id]
            watermark: str | None = format_watermark(current)
            if context.watermark is not None and current == earlier:
                watermark = context.watermark
        else:
            watermark = context.watermark
            totals.note(REASON_SESSIONS_OFF)

        status = "complete"
        problems = []
        if totals.unread:
            problems.append(f"{totals.unread} items not read")
        if totals.malformed:
            problems.append(f"{totals.malformed} malformed session lines")
        if problems:
            status = "partial"
        coverage = Coverage(
            source=self.name,
            status=status,
            reason="; ".join(problems + totals.notes),
            found=totals.found,
            read=totals.read,
            excluded=totals.excluded,
            format_version=FORMAT_VERSION,
        )
        return memory_records + session_records, coverage, watermark

    def _stop(
        self, context: SourceContext, status: str, reason: str, format_version: str = ""
    ) -> tuple[list[Record], Coverage, str | None]:
        coverage = Coverage(source=self.name, status=status, reason=reason, format_version=format_version)
        return [], coverage, context.watermark

    def _read_memory(
        self,
        context: SourceContext,
        memory: str,
        project: str,
        used_locators: set[str],
        totals: _Totals,
        records: list[Record],
    ) -> None:
        names = _names(memory)
        if names is None:
            totals.found += 1
            totals.unread += 1
            return
        for name in names:
            totals.found += 1
            path = os.path.join(memory, name)
            if not name.lower().endswith(MEMORY_SUFFIX) or not _is_plain(path, want_directory=False):
                totals.excluded += 1
                continue
            try:
                if os.path.getsize(path) > pathsafe.DEFAULT_LIMIT_BYTES:
                    totals.unread += 1
                    continue
                content = Path(path).read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                totals.unread += 1
                continue
            totals.read += 1
            records.append(
                Record.create(
                    source=self.name,
                    trust=TRUST_MEMORY,
                    clone_id=context.repo.clone_id,
                    locator=_unique(MEMORY_LOCATOR_PREFIX + name, used_locators, project),
                    content=redact.redact(content)[0],
                )
            )


ADAPTER = ClaudeCodeAdapter()
