"""The source adapter for the Codex memories and sessions of one repository.

All knowledge of the Codex storage format is in this module. The facts come
from the research record ``docs/research/harnesses.md`` (Codex CLI 0.169.0).
The formats are observed, not documented, so the adapter checks each shape
that it reads. It returns ``failed`` for a shape that it does not know.

The adapter reads two stores below ``<home>/.codex``:

- ``sessions/**/rollout-*.jsonl``: the session history (trust ``transcript``).
  The first line has the type ``session_meta``. Its payload has ``id`` and
  ``cwd``. Lines with the type ``response_item`` hold the messages. Lines
  with the type ``turn_context`` can also have ``payload.cwd``.
- ``memories/MEMORY.md``: the memories (trust ``agent_memory``). The store is
  global. A block starts with ``# Task Group:``. The line
  ``applies_to: cwd=<absolute path>; ...`` is the only link to a directory.

The adapter does not read these stores, because the research record gives no
format or no link to a directory for them: ``memories_v2/``,
``memory_summary.md``, ``raw_memories.md``, ``rollout_summaries/``,
``memories_1.sqlite`` and ``history.jsonl``. Thus the adapter opens no SQLite
database.

A session or a memory block belongs to the repository only by its real path.
The path must be the work tree, a worktree of the same clone, or a directory
below one of them that is not in a nested repository. The adapter never uses
the repository name or a remote name. It excludes a session that has no
absolute path, a session that belongs to a different repository, and a session
whose records name more than one repository.

From a session, the adapter keeps the text of the user messages and of the
assistant messages. The research record gives no shape for a tool call, so
the adapter keeps no tool name and no tool output. It does not guess.

The watermark is JSON text: a map from the session identifier to the size,
the modification time and the content hash of the session file. A session
that did not change is not returned again. The memory records are returned in
each call.

The adapter only reads. It opens each file for reading.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any, Iterator

from dream.adapters.base import SourceAdapter, SourceContext
from dream.records import Coverage, Record
from dream.redact import redact
from dream.repo_identity import RepoIdentity

SOURCE_NAME = "codex"
TRUST_MEMORY = "agent_memory"
TRUST_SESSION = "transcript"
WATERMARK_VERSION = 1

#: The names that this module gives to the two shapes that it knows.
SESSION_FORMAT = "rollout-jsonl-1"
MEMORY_FORMAT = "memory-md-1"

STORE_DIRECTORY = ".codex"
SESSIONS_DIRECTORY = "sessions"
MEMORY_DIRECTORY = "memories"
MEMORY_FILE = "MEMORY.md"
#: A memory store whose format the research record does not give.
UNKNOWN_MEMORY_DIRECTORY = "memories_v2"
#: The locator of each memory record. It is relative to the home directory.
MEMORY_LOCATOR = f"{STORE_DIRECTORY}/{MEMORY_DIRECTORY}/{MEMORY_FILE}"

#: The adapter cuts the text of one message after this number of characters.
MAX_MESSAGE_CHARS = 4000
#: The adapter does not read a session file that is larger than this.
MAX_SESSION_BYTES = 64 * 1024 * 1024
#: The adapter does not read a memory file that is larger than this.
MAX_MEMORY_BYTES = 4 * 1024 * 1024
#: The largest number of Codex versions in ``Coverage.format_version``.
MAX_VERSIONS_SHOWN = 5

CUT_MARK = "\n[cut]"

REASON_DISABLED = "the configuration turns this source off"
REASON_NO_HOME = "the home directory does not exist"
REASON_NO_STORE = "no Codex store on this machine"
REASON_STORE_OUTSIDE = "the Codex store is not below the home directory"
REASON_NO_SESSIONS = "no session store"
REASON_NO_MEMORY = "no memory store"
REASON_HISTORY_OFF = "the configuration turns the session history off"
REASON_MEMORY_V2 = "the memory store memories_v2 is unavailable: the research record does not give its format"
REASON_MEMORY_FORMAT = "the memory file has a format that the adapter does not know"

_ROLES = ("user", "assistant")
_MEMORY_HEADING = re.compile(r"^# Task Group:")
_MEMORY_PATH = re.compile(r"^applies_to:\s*cwd=([^;]*)")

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


def _belongs(path_text: Any, roots: frozenset[str]) -> bool:
    """Return true when the path is in the target repository.

    The path must be absolute. Its real path must be one of the roots, or the
    nearest directory above it that holds a ``.git`` entry must be one of the
    roots. Thus a path in a nested repository or in a submodule does not
    belong to the target repository.
    """
    if not isinstance(path_text, str) or not path_text or not os.path.isabs(path_text):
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


def _message_text(content: Any) -> str:
    """Return the text of a message. A part counts when it has a ``text`` key, of any type."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = [part["text"] for part in content if isinstance(part, dict) and isinstance(part.get("text"), str)]
    return "\n".join(part for part in parts if part)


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
    """The counts and the records of one store."""

    present: bool = False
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
    problems: list[str] = field(default_factory=list)


class CodexAdapter(SourceAdapter):
    """Read the Codex memories and sessions that belong to the target repository."""

    name = SOURCE_NAME

    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        if not context.config.sources.codex:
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
        except (OSError, ValueError) as error:
            return self._stop(context, "failed", f"cannot read the Codex store: {type(error).__name__}")

        roots = _worktree_roots(context.repo)
        history = bool(context.config.repository.include_session_history)
        earlier = parse_watermark(context.watermark)

        sessions = _Result()
        if history:
            sessions = self._read_sessions(context, real_home, store, roots, earlier)
        memory = self._read_memory(context, real_home, store, roots)
        unknown_memory = os.path.lexists(os.path.join(store, UNKNOWN_MEMORY_DIRECTORY))

        notes: list[str] = []
        if not history:
            notes.append(REASON_HISTORY_OFF)
        elif not sessions.present:
            notes.append(REASON_NO_SESSIONS)
        if not memory.present:
            notes.append(REASON_NO_MEMORY)
        if unknown_memory:
            notes.append(REASON_MEMORY_V2)

        if not sessions.present and not memory.present:
            return self._stop(context, "unavailable", "; ".join(notes))

        # A format that the adapter does not know: stop. Do not guess.
        failures: list[str] = []
        if sessions.unknown_format and not sessions.known:
            failures.append(
                f"{sessions.unknown_format} session files have a format that the adapter does not know"
            )
        if memory.unknown_format:
            failures.append(REASON_MEMORY_FORMAT)
        if failures:
            return self._stop(context, "failed", "; ".join(failures))

        problems = list(sessions.problems) + list(memory.problems)
        if sessions.unknown_format:
            problems.append(f"{sessions.unknown_format} session files with a format that is not known were not read")
        if sessions.bad_files:
            problems.append(f"{sessions.bad_files} session files with a bad first record were not read")
        if sessions.bad_records:
            problems.append(f"{sessions.bad_records} bad records in the session files")
        if sessions.unread + memory.unread:
            problems.append(f"{sessions.unread + memory.unread} files were not read")
        if unknown_memory:
            problems.append(REASON_MEMORY_V2)

        status = "partial" if problems else "complete"
        reason = "; ".join(problems if problems else notes)

        formats: list[str] = []
        if sessions.known:
            versions = sorted(sessions.versions)
            shown = ", ".join(versions[-MAX_VERSIONS_SHOWN:])
            formats.append(f"{SESSION_FORMAT} (codex-cli {shown})" if shown else SESSION_FORMAT)
        if memory.known:
            formats.append(MEMORY_FORMAT)

        coverage = Coverage(
            source=self.name,
            status=status,
            reason=reason,
            found=sessions.found + memory.found,
            read=sessions.read + memory.read,
            excluded=sessions.excluded + memory.excluded,
            format_version="; ".join(formats),
        )

        watermark = context.watermark
        if history and (context.watermark is None or sessions.sessions != earlier):
            watermark = format_watermark(sessions.sessions)
        return memory.records + sessions.records, coverage, watermark

    def _stop(self, context: SourceContext, status: str, reason: str) -> tuple[list[Record], Coverage, str | None]:
        return [], Coverage(source=self.name, status=status, reason=reason), context.watermark

    # Sessions

    @staticmethod
    def _session_files(directory: str) -> Iterator[str]:
        for folder, names, files in os.walk(directory, followlinks=False):
            names.sort()
            for name in sorted(files):
                if name.startswith("rollout-") and name.endswith(".jsonl"):
                    yield os.path.join(folder, name)

    def _read_sessions(
        self,
        context: SourceContext,
        real_home: str,
        store: str,
        roots: frozenset[str],
        earlier: dict[str, tuple[int, int, str]],
    ) -> _Result:
        result = _Result()
        directory = os.path.join(store, SESSIONS_DIRECTORY)
        if not os.path.isdir(directory):
            return result
        result.present = True
        for path in self._session_files(directory):
            result.found += 1
            try:
                if not os.path.isfile(path) or not _is_inside(real_home, _key(path)):
                    result.unread += 1
                    continue
                self._read_session(context, path, roots, earlier, result)
            except (OSError, ValueError):
                result.unread += 1
        return result

    def _read_session(
        self,
        context: SourceContext,
        path: str,
        roots: frozenset[str],
        earlier: dict[str, tuple[int, int, str]],
        result: _Result,
    ) -> None:
        with open(path, "rb") as handle:
            status = os.fstat(handle.fileno())
            first = handle.readline(MAX_SESSION_BYTES + 1)
            try:
                meta = _load_line(first)
            except ValueError:
                result.bad_files += 1
                return
            payload = meta.get("payload") if isinstance(meta, dict) else None
            if (
                not isinstance(meta, dict)
                or meta.get("type") != "session_meta"
                or not isinstance(payload, dict)
                or not isinstance(payload.get("id"), str)
                or not payload["id"]
            ):
                result.unknown_format += 1
                return
            result.known += 1
            session_id = payload["id"]
            version = payload.get("cli_version")
            if isinstance(version, str) and version and len(version) <= 40:
                result.versions.add(version)

            # No path, or the path of a different repository: leave the session out.
            if not _belongs(payload.get("cwd"), roots):
                result.excluded += 1
                return
            if session_id in result.sessions:
                # A second file with the same identifier. The adapter cannot tell which one is correct.
                result.bad_files += 1
                return

            old = earlier.get(session_id)
            size, modified = status.st_size, status.st_mtime_ns
            if old is not None and old[0] == size and old[1] == modified:
                result.sessions[session_id] = old
                result.read += 1
                return
            if size > MAX_SESSION_BYTES:
                if old is not None:
                    result.sessions[session_id] = old
                result.unread += 1
                return
            rest = handle.read(MAX_SESSION_BYTES + 1)

        digest = hashlib.sha256(first + rest).hexdigest()
        if old is not None and old[2] == digest:
            result.sessions[session_id] = (size, modified, digest)
            result.read += 1
            return

        records: list[Record] = []
        bad = 0
        for number, line in enumerate(rest.split(b"\n"), start=2):
            if not line.strip():
                continue
            try:
                item = _load_line(line)
            except ValueError:
                bad += 1
                continue
            if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                bad += 1
                continue
            body = item.get("payload")
            if item["type"] == "turn_context":
                if isinstance(body, dict) and "cwd" in body and not _belongs(body["cwd"], roots):
                    # The session names more than one repository.
                    result.excluded += 1
                    return
                continue
            if item["type"] != "response_item":
                continue
            if not isinstance(body, dict):
                bad += 1
                continue
            role = body.get("role")
            if role not in _ROLES:
                continue
            text = _message_text(body.get("content"))
            if not text.strip():
                continue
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
                    content=_clean(f"{role}: {text}"),
                )
            )
        result.records.extend(records)
        result.bad_records += bad
        result.sessions[session_id] = (size, modified, digest)
        result.read += 1

    # Memories

    def _read_memory(self, context: SourceContext, real_home: str, store: str, roots: frozenset[str]) -> _Result:
        result = _Result()
        path = os.path.join(store, MEMORY_DIRECTORY, MEMORY_FILE)
        if not os.path.lexists(path):
            return result
        result.present = True
        try:
            if not os.path.isfile(path) or not _is_inside(real_home, _key(path)):
                result.unread += 1
                return result
            with open(path, "rb") as handle:
                data = handle.read(MAX_MEMORY_BYTES + 1)
            if len(data) > MAX_MEMORY_BYTES:
                result.unread += 1
                return result
            text = data.decode("utf-8")
        except (OSError, ValueError):
            result.unread += 1
            return result

        lines = text.replace("\r\n", "\n").split("\n")
        starts = [index for index, line in enumerate(lines) if _MEMORY_HEADING.match(line)]
        if not starts:
            if text.strip():
                result.unknown_format = 1
            else:
                result.known = 1
            return result
        result.known = 1
        for position, start in enumerate(starts):
            end = starts[position + 1] if position + 1 < len(starts) else len(lines)
            while end > start + 1 and not lines[end - 1].strip():
                end -= 1
            block = lines[start:end]
            result.found += 1
            paths = {match.group(1).strip() for match in map(_MEMORY_PATH.match, block) if match}
            # No path, or more than one path: the block is ambiguous.
            if len(paths) != 1 or not _belongs(next(iter(paths)), roots):
                result.excluded += 1
                continue
            result.read += 1
            result.records.append(
                Record.create(
                    source=self.name,
                    trust=TRUST_MEMORY,
                    clone_id=context.repo.clone_id,
                    locator=MEMORY_LOCATOR,
                    start=start + 1,
                    end=end,
                    content=redact("\n".join(block) + "\n")[0],
                )
            )
        return result


ADAPTER = CodexAdapter()
