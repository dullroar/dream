"""The source adapter for export files that the user supplies.

This is the supported path for a store that no adapter can read, for example
an export of the Copilot server-side memory. The user puts the export files
in this directory::

    <state directory>/imports/<clone_id>/

The state directory comes from ``dream.userdirs.state_dir()``. The adapter
reads only the files that are directly in that directory. It does not read a
subdirectory.

This version knows two formats. The file name extension selects the format:

- ``*.md``: a Markdown file. The file is one record with the trust
  ``agent_memory``. ``start`` is 1 and ``end`` is the number of lines.
- ``*.jsonl``: a JSON Lines file. Each line that is not empty is one JSON
  object with the keys ``timestamp``, ``role`` and ``text``. The three values
  are text. Each line is one record with the trust ``transcript``. ``start``
  and ``end`` are the line number.

The locator of each record is ``import:`` plus the file name. This is the
provenance: it shows that the content came from an import of the user and
from which file.

The adapter fails closed. If one file has a format that the adapter does not
know, the status is ``failed``, the reason names the file, and the adapter
returns no records. It does not guess a format.

The adapter refuses a file that is not in the import directory. A link (or a
different redirection) is refused, and so is an entry that is not a regular
file. A clone identifier that is not a simple name is refused, so that the
identifier cannot point at a different directory.

The adapter applies ``redact.redact`` to each content. It leaves out a file
whose name shows that it can hold secrets, and a file whose name starts with
a period. It leaves out the JSON Lines files when the configuration turns
the session history off.

The adapter returns all records in each call. The watermark is a hash of the
file names and of the file contents. It stays the same when no file changed.

The adapter only reads. It opens each file for reading.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from typing import Any

from dream import userdirs
from dream.adapters.base import SourceAdapter, SourceContext
from dream.errors import DreamError
from dream.pathsafe import resolve_inside
from dream.records import Coverage, Record
from dream.redact import is_restricted_path, redact

SOURCE_NAME = "imported"
TRUST_MARKDOWN = "agent_memory"
TRUST_JSON_LINES = "transcript"

IMPORTS_DIRECTORY = "imports"
LOCATOR_PREFIX = "import:"

MARKDOWN_SUFFIX = ".md"
JSON_LINES_SUFFIX = ".jsonl"
#: The names that this module gives to the two formats that it knows.
MARKDOWN_FORMAT = "import-md-1"
JSON_LINES_FORMAT = "import-jsonl-1"
JSON_LINES_KEYS = ("timestamp", "role", "text")

#: The adapter does not read an import file that is larger than this.
MAX_IMPORT_BYTES = 16 * 1024 * 1024
#: The largest length of a ``timestamp`` value and of a ``role`` value.
MAX_FIELD_CHARS = 40
#: The largest number of file names in one reason.
MAX_NAMES_SHOWN = 5

REASON_NO_DIRECTORY = "no import directory for this repository"
REASON_BAD_CLONE_ID = "the clone identifier is not a simple name"
REASON_DIRECTORY_OUTSIDE = "the import directory resolves outside the imports directory"
REASON_HISTORY_OFF = "the configuration turns the session history off"

_CLONE_ID = re.compile(r"[A-Za-z0-9_-]+")


class _UnknownFormat(Exception):
    """The file does not have a format that the adapter knows."""


def import_directory(clone_id: str) -> str:
    """Return the real path of the import directory of one clone.

    The directory does not have to exist. Raise ``DreamError`` when the clone
    identifier is not a simple name, or when the directory resolves outside
    ``<state directory>/imports`` (for example through a link).
    """
    if not isinstance(clone_id, str) or not _CLONE_ID.fullmatch(clone_id):
        raise DreamError(REASON_BAD_CLONE_ID)
    root = os.path.join(os.fspath(userdirs.state_dir()), IMPORTS_DIRECTORY)
    if not os.path.isdir(root):
        return os.path.join(os.path.realpath(root), clone_id)
    try:
        return str(resolve_inside(root, clone_id))
    except DreamError:
        raise DreamError(REASON_DIRECTORY_OUTSIDE) from None


def _names(names: list[str]) -> str:
    """Return the file names for a reason. The list is short and has no control characters."""
    shown = [json.dumps(name[:80], ensure_ascii=True) for name in names[:MAX_NAMES_SHOWN]]
    if len(names) > MAX_NAMES_SHOWN:
        shown.append(f"and {len(names) - MAX_NAMES_SHOWN} more")
    return ", ".join(shown)


def _read_bytes(path: str) -> bytes | None:
    """Return the content of a regular file. Return ``None`` for a path that the adapter refuses.

    The function does not follow a link in the last part of the path, where
    the platform can prevent that.
    """
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            return None
        data = handle.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        return None
    return data


def _decode(data: bytes) -> str:
    """Return the text of the file. Raise ``_UnknownFormat`` for data that is not UTF-8 text."""
    if b"\x00" in data:
        raise _UnknownFormat("the file is binary")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _UnknownFormat("the file is not UTF-8 text") from None


def _is_field(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= MAX_FIELD_CHARS and "\n" not in value and "\r" not in value


class ImportedAdapter(SourceAdapter):
    """Read the export files that the user put in the import directory of the clone."""

    name = SOURCE_NAME

    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        try:
            directory = import_directory(context.repo.clone_id)
        except DreamError as error:
            return self._stop(context, "failed", str(error))
        try:
            if not os.path.isdir(directory):
                return self._stop(context, "unavailable", REASON_NO_DIRECTORY)
            with os.scandir(directory) as entries:
                names = sorted(entry.name for entry in entries)
        except (OSError, ValueError) as error:
            return self._stop(context, "failed", f"cannot read the import directory: {type(error).__name__}")

        history = bool(context.config.repository.include_session_history)
        records: list[Record] = []
        digests: list[tuple[str, str]] = []
        formats: set[str] = set()
        refused: list[str] = []
        unread: list[str] = []
        unknown: list[str] = []
        directories = 0
        excluded = 0
        history_excluded = 0
        read = 0

        for name in names:
            path = os.path.join(directory, name)
            # `directory` is a real path. Thus a different real path shows a
            # link, a junction or a different type of redirection.
            try:
                real_path = os.path.realpath(path)
            except (OSError, ValueError):
                refused.append(name)
                continue
            if os.path.islink(path) or os.path.normcase(real_path) != os.path.normcase(path):
                refused.append(name)
                continue
            if os.path.isdir(path):
                directories += 1
                continue
            if name.startswith(".") or is_restricted_path(name):
                excluded += 1
                continue
            suffix = os.path.splitext(name)[1].lower()
            if suffix not in (MARKDOWN_SUFFIX, JSON_LINES_SUFFIX):
                unknown.append(name)
                continue
            if suffix == JSON_LINES_SUFFIX and not history:
                history_excluded += 1
                continue
            try:
                data = _read_bytes(path)
            except (OSError, ValueError):
                data = None
            if data is None:
                unread.append(name)
                continue
            try:
                text = _decode(data)
                if suffix == MARKDOWN_SUFFIX:
                    records.extend(self._markdown(context, name, text))
                    formats.add(MARKDOWN_FORMAT)
                else:
                    records.extend(self._json_lines(context, name, text))
                    formats.add(JSON_LINES_FORMAT)
            except _UnknownFormat:
                unknown.append(name)
                continue
            digests.append((name, hashlib.sha256(data).hexdigest()))
            read += 1

        found = len(names) - directories
        excluded += history_excluded

        # A format that the adapter does not know: stop. Do not guess.
        if unknown:
            reason = f"{len(unknown)} import files have a format that the adapter does not know: {_names(unknown)}"
            coverage = Coverage(source=self.name, status="failed", reason=reason, found=found, excluded=excluded)
            return [], coverage, context.watermark

        problems: list[str] = []
        if refused:
            problems.append(
                f"{len(refused)} entries are not files in the import directory and were refused: {_names(refused)}"
            )
        if unread:
            problems.append(f"{len(unread)} files were not read: {_names(unread)}")
        if directories:
            problems.append(f"{directories} subdirectories were not read")
        notes: list[str] = []
        if history_excluded:
            notes.append(REASON_HISTORY_OFF)

        coverage = Coverage(
            source=self.name,
            status="partial" if problems else "complete",
            reason="; ".join(problems if problems else notes),
            found=found,
            read=read,
            excluded=excluded,
            format_version="; ".join(sorted(formats)),
        )
        text = json.dumps(digests, ensure_ascii=True, separators=(",", ":"))
        return records, coverage, hashlib.sha256(text.encode("ascii")).hexdigest()

    def _stop(self, context: SourceContext, status: str, reason: str) -> tuple[list[Record], Coverage, str | None]:
        return [], Coverage(source=self.name, status=status, reason=reason), context.watermark

    def _markdown(self, context: SourceContext, name: str, text: str) -> list[Record]:
        """Return the one record of a Markdown file. An empty file gives no record."""
        text = text.replace("\r\n", "\n")
        if not text.strip():
            return []
        lines = text.count("\n") + (0 if text.endswith("\n") else 1)
        return [
            Record.create(
                source=self.name,
                trust=TRUST_MARKDOWN,
                clone_id=context.repo.clone_id,
                locator=LOCATOR_PREFIX + name,
                start=1,
                end=lines,
                content=redact(text)[0],
            )
        ]

    def _json_lines(self, context: SourceContext, name: str, text: str) -> list[Record]:
        """Return one record for each line. Raise ``_UnknownFormat`` for a line with a different shape."""
        records: list[Record] = []
        for number, line in enumerate(text.split("\n"), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                raise _UnknownFormat(f"line {number} is not JSON") from None
            if not isinstance(item, dict) or any(key not in item for key in JSON_LINES_KEYS):
                raise _UnknownFormat(f"line {number} does not have the keys")
            moment, role, body = (item[key] for key in JSON_LINES_KEYS)
            if not _is_field(moment) or not _is_field(role) or not role.strip() or not isinstance(body, str):
                raise _UnknownFormat(f"line {number} has a value of the wrong type")
            records.append(
                Record.create(
                    source=self.name,
                    trust=TRUST_JSON_LINES,
                    clone_id=context.repo.clone_id,
                    locator=LOCATOR_PREFIX + name,
                    start=number,
                    end=number,
                    timestamp=moment,
                    content=redact(f"{role.strip()}: {body}")[0],
                )
            )
        return records


ADAPTER = ImportedAdapter()
