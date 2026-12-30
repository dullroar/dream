"""The source adapter for the instructions, skills and documents of the repository.

The adapter reads these files of the target repository when they exist.

Instructions (trust ``instructions``):

- ``AGENTS.md`` and ``CLAUDE.md``, at all depths;
- each file below ``.claude/rules`` and below ``.github/instructions``;
- ``.github/copilot-instructions.md``;
- each ``SKILL.md`` below ``.claude/skills``, ``.agents/skills`` and ``.github/skills``.

Documents (trust ``approved_spec``):

- additional root guides only with explicit document permission;
- each file whose name starts with ``README``, at all depths;
- each Markdown file below ``docs``, ``specs``, ``plans`` and ``adr``.

The adapter does not read below the memory directory: the adapter
``repository_memory`` reads it. The adapter does not read source code. It
selects a file by its path only, and it opens only the files that it selects.

The adapter does not go into a directory for which ``pathsafe.is_skipped_dir``
is true, and it does not follow a symlink to a directory. It does not read a
file for which ``redact.is_restricted_path`` is true. It counts such a file in
``excluded``.

The configuration key ``sources.instructions`` turns off the instruction files
that are not skills. The key ``sources.skills`` turns off the ``SKILL.md``
files. The documents have no key.

The watermark is JSON text: a map from the path of each file to its content
hash, as in the memory adapter.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from dream import pathsafe, prose, redact
from dream.adapters.base import SourceAdapter, SourceContext
from dream.adapters.repository_memory import format_watermark, parse_watermark
from dream.errors import DreamError
from dream.records import Coverage, Record

SOURCE_NAME = "documents"
TRUST_INSTRUCTIONS = "instructions"
TRUST_DOCUMENTS = "approved_spec"

# The kinds of file. A kind selects the trust and the configuration key.
KIND_INSTRUCTIONS = "instructions"
KIND_SKILLS = "skills"
KIND_DOCUMENTS = "documents"

REASON_RESTRICTED = "restricted-file"
REASON_NOT_UTF8 = "not-utf-8"

_INSTRUCTION_NAMES = frozenset({"agents.md", "claude.md"})
_INSTRUCTION_FILES = frozenset({(".github", "copilot-instructions.md")})
_INSTRUCTION_DIRS = ((".claude", "rules"), (".github", "instructions"))
_SKILL_NAME = "skill.md"
_SKILL_DIRS = ((".claude", "skills"), (".agents", "skills"), (".github", "skills"))
_DOCUMENT_DIRS = frozenset({"docs", "specs", "plans", "adr"})
_DOCUMENT_PREFIX = "readme"
_MARKDOWN_SUFFIXES = (".md", ".markdown")

# The adapter leaves these paths out on purpose. They do not make the coverage partial.
_EXCLUDED_REASONS = frozenset(
    {
        REASON_RESTRICTED,
        pathsafe.REASON_SKIPPED_DIR,
        pathsafe.REASON_SYMLINK_OUTSIDE,
        pathsafe.REASON_NOT_REGULAR,
        pathsafe.REASON_BINARY,
    }
)


@dataclass(frozen=True)
class DocumentsDelta:
    """The result of one read of the instructions and the documents.

    ``records`` has all current records, in the order of the paths.
    ``changed`` has the locators of the records that are new or changed
    against the watermark. ``deleted`` has the paths that are in the watermark
    and that are not in the repository now. ``unread`` has the paths that the
    adapter could not read; such a path is not in ``deleted``.
    """

    records: tuple[Record, ...]
    coverage: Coverage
    watermark: str | None
    changed: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()
    unread: tuple[str, ...] = ()

    def changed_records(self) -> tuple[Record, ...]:
        """Return the records that are new or changed against the watermark."""
        wanted = set(self.changed)
        return tuple(record for record in self.records if record.locator in wanted)


def classify_path(relative: str) -> str | None:
    """Return the kind of a path relative to the repository, or ``None``.

    The path uses ``/``. The comparison ignores case, because some file
    systems ignore case. The function does not examine the file.
    """
    parts = tuple(part.casefold() for part in relative.split("/") if part)
    if not parts:
        return None
    name = parts[-1]
    if name == _SKILL_NAME and len(parts) > 3 and parts[:2] in _SKILL_DIRS:
        return KIND_SKILLS
    if name in _INSTRUCTION_NAMES or parts in _INSTRUCTION_FILES:
        return KIND_INSTRUCTIONS
    if len(parts) > 2 and parts[:2] in _INSTRUCTION_DIRS:
        return KIND_INSTRUCTIONS
    if name.startswith(_DOCUMENT_PREFIX):
        return KIND_DOCUMENTS
    if len(parts) > 1 and parts[0] in _DOCUMENT_DIRS and name.endswith(_MARKDOWN_SUFFIXES):
        return KIND_DOCUMENTS
    return None


def trust_of(kind: str) -> str:
    """Return the trust value of the records of a kind."""
    return TRUST_DOCUMENTS if kind == KIND_DOCUMENTS else TRUST_INSTRUCTIONS


def _is_below(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory + "/")


def _same_path(left: str, right: str) -> bool:
    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))


def _is_inside(real_root: str, real_path: str) -> bool:
    root = os.path.normcase(real_root)
    try:
        return os.path.commonpath([root, os.path.normcase(real_path)]) == root
    except ValueError:
        # The paths are on different drives.
        return False


class DocumentsAdapter(SourceAdapter):
    """Read the instructions, the skills and the documents of the repository."""

    name = SOURCE_NAME

    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        delta = self.collect_delta(context)
        return list(delta.records), delta.coverage, delta.watermark

    def collect_delta(self, context: SourceContext) -> DocumentsDelta:
        """Read the files and compare them with the watermark."""
        sources = context.config.sources
        off = set()
        if not sources.instructions:
            off.add(KIND_INSTRUCTIONS)
        if not sources.skills:
            off.add(KIND_SKILLS)

        real_root = os.path.realpath(context.repo.root)
        if not os.path.isdir(real_root):
            return self._failed(context, "the repository root is not a directory")
        try:
            memory = str(pathsafe.resolve_inside(real_root, context.config.repository.memory_directory))
        except DreamError:
            # The memory adapter reports a bad memory path. No directory to leave out here.
            memory = ""

        candidates: list[tuple[str, str, str]] = []  # (locator, path, kind)
        unread: list[pathsafe.Skipped] = []
        self._walk(real_root, real_root, memory, off, candidates, unread)
        # Additional root guides are opt-in. Do not expand the default
        # transmission scope, follow a link or bypass memory exclusions.
        for name in sorted(prose.ROOT_GUIDES.intersection(context.config.apply.allowed_paths)):
            path = os.path.join(real_root, name)
            if _same_path(os.path.realpath(path), path) and os.path.isfile(path) and not _same_path(memory, path):
                candidates.append((name, path, KIND_DOCUMENTS))
        candidates.sort(key=lambda item: item[0].split("/"))

        records: list[Record] = []
        excluded: list[pathsafe.Skipped] = []
        for locator, path, kind in candidates:
            content, problem = self._read(real_root, path, memory)
            if content is None:
                entry = pathsafe.Skipped(locator, problem)
                (excluded if problem in _EXCLUDED_REASONS else unread).append(entry)
                continue
            records.append(
                Record.create(
                    source=self.name,
                    trust=trust_of(kind),
                    clone_id=context.repo.clone_id,
                    locator=locator,
                    content=content,
                )
            )
        return self._finish(context, records, excluded, unread, off)

    def _walk(
        self,
        real_root: str,
        directory: str,
        memory: str,
        off: set[str],
        candidates: list[tuple[str, str, str]],
        unread: list[pathsafe.Skipped],
    ) -> None:
        """Add the selected files below ``directory`` to ``candidates``.

        ``directory`` is a real path. The function opens no file.
        """
        try:
            with os.scandir(directory) as entries:
                names = sorted(entry.name for entry in entries)
        except OSError:
            relative = Path(os.path.relpath(directory, real_root)).as_posix()
            unread.append(pathsafe.Skipped(relative, pathsafe.REASON_UNREADABLE))
            return
        for name in names:
            path = os.path.join(directory, name)
            if os.path.isdir(path):
                # A different real path shows a symlink, a junction or a
                # different type of redirection. Do not follow it.
                is_link = os.path.islink(path) or not _same_path(os.path.realpath(path), path)
                if is_link or pathsafe.is_skipped_dir(name) or (memory and _same_path(path, memory)):
                    continue
                self._walk(real_root, path, memory, off, candidates, unread)
                continue
            locator = Path(os.path.relpath(path, real_root)).as_posix()
            kind = classify_path(locator)
            if kind is not None and kind not in off:
                candidates.append((locator, path, kind))

    def _read(self, real_root: str, path: str, memory: str) -> tuple[str | None, str]:
        """Return ``(content, "")``, or ``(None, reason)`` for a file that the adapter does not read."""
        real_path = os.path.realpath(path)
        if redact.is_restricted_path(path) or redact.is_restricted_path(real_path):
            return None, REASON_RESTRICTED
        if os.path.islink(path) or not _same_path(real_path, path):
            if not _is_inside(real_root, real_path):
                return None, pathsafe.REASON_SYMLINK_OUTSIDE
            relative = Path(os.path.relpath(real_path, real_root))
            if any(pathsafe.is_skipped_dir(part) for part in relative.parts[:-1]):
                return None, pathsafe.REASON_SKIPPED_DIR
            if memory and _is_inside(memory, real_path):
                # The memory adapter reads the target.
                return None, pathsafe.REASON_SKIPPED_DIR
        try:
            info = os.stat(path)
            if not stat.S_ISREG(info.st_mode):
                return None, pathsafe.REASON_NOT_REGULAR
            if info.st_size > pathsafe.DEFAULT_LIMIT_BYTES:
                return None, pathsafe.REASON_TOO_LARGE
            with open(path, "rb") as handle:
                data = handle.read(pathsafe.DEFAULT_LIMIT_BYTES + 1)
        except FileNotFoundError:
            # For example, a symlink to a file that does not exist.
            return None, pathsafe.REASON_NOT_REGULAR
        except OSError:
            return None, pathsafe.REASON_UNREADABLE
        if len(data) > pathsafe.DEFAULT_LIMIT_BYTES:
            return None, pathsafe.REASON_TOO_LARGE
        if b"\x00" in data[: pathsafe.SNIFF_BYTES]:
            return None, pathsafe.REASON_BINARY
        try:
            return data.decode("utf-8"), ""
        except UnicodeDecodeError:
            return None, REASON_NOT_UTF8

    def _failed(self, context: SourceContext, reason: str) -> DocumentsDelta:
        coverage = Coverage(source=self.name, status="failed", reason=reason)
        return DocumentsDelta(records=(), coverage=coverage, watermark=context.watermark)

    def _finish(
        self,
        context: SourceContext,
        records: list[Record],
        excluded: list[pathsafe.Skipped],
        unread: list[pathsafe.Skipped],
        off: set[str],
    ) -> DocumentsDelta:
        current = {record.locator: record.content_hash for record in records}
        earlier = parse_watermark(context.watermark)
        changed = tuple(path for path, digest in current.items() if earlier.get(path) != digest)

        # A path that the adapter could not read, or that the configuration
        # turns off, is not a deleted path. Its earlier hash stays in the
        # watermark, so that a later read can tell if the file changed.
        unread_paths = [entry.path for entry in unread]
        kept = {
            path: digest
            for path, digest in earlier.items()
            if path not in current
            and (classify_path(path) in off or any(_is_below(path, bad) for bad in unread_paths))
        }
        deleted = tuple(sorted(path for path in earlier if path not in current and path not in kept))

        files = {**kept, **current}
        if context.watermark is not None and files == earlier:
            watermark: str | None = context.watermark
        else:
            watermark = format_watermark(files)

        status = "complete"
        reason = ""
        if unread:
            status = "partial"
            counts: dict[str, int] = {}
            for entry in unread:
                counts[entry.reason] = counts.get(entry.reason, 0) + 1
            reason = "not read: " + ", ".join(f"{count} {name}" for name, count in sorted(counts.items()))
        elif off:
            reason = "the configuration turns off: " + ", ".join(sorted(off))
        coverage = Coverage(
            source=self.name,
            status=status,
            reason=reason,
            found=len(records) + len(excluded) + len(unread),
            read=len(records),
            excluded=len(excluded),
        )
        return DocumentsDelta(
            records=tuple(records),
            coverage=coverage,
            watermark=watermark,
            changed=changed,
            deleted=deleted,
            unread=tuple(sorted(unread_paths)),
        )


ADAPTER = DocumentsAdapter()
