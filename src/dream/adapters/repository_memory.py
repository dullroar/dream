"""The source adapter for the memory directory of the repository.

The adapter reads each text file below the configured memory directory
(default ``memory``), at all depths. It includes nested index files and files
that Git does not track. It does not use Git. One file gives one record with
the trust ``shared_memory``. The content is the full text of the file, with
the front matter. The adapter does not impose a format.

The watermark is JSON text: a map from the path of each file to its content
hash. ``collect`` returns all current records. ``collect_delta`` returns the
same data, and also tells which records are new or changed against the
watermark and which paths were deleted.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from dream import pathsafe
from dream.adapters.base import SourceAdapter, SourceContext
from dream.errors import DreamError
from dream.records import Coverage, Record

SOURCE_NAME = "repository_memory"
TRUST = "shared_memory"
WATERMARK_VERSION = 1

REASON_NO_DIRECTORY = "no memory directory"
REASON_DISABLED = "the configuration turns this source off"
REASON_NOT_UTF8 = "not-utf-8"

# The adapter leaves these paths out on purpose. They do not make the coverage partial.
_EXCLUDED_REASONS = frozenset(
    {
        pathsafe.REASON_SKIPPED_DIR,
        pathsafe.REASON_SYMLINK_DIR,
        pathsafe.REASON_SYMLINK_OUTSIDE,
        pathsafe.REASON_NOT_REGULAR,
        pathsafe.REASON_BINARY,
        pathsafe.REASON_RESTRICTED,
    }
)


@dataclass(frozen=True)
class MemoryDelta:
    """The result of one read of the memory directory.

    ``records`` has all current records, in the order of the paths.
    ``changed`` has the locators of the records that are new or changed
    against the watermark. ``deleted`` has the paths that are in the watermark
    and that are not in the directory now. ``unread`` has the paths that the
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


def parse_watermark(text: str | None) -> dict[str, str]:
    """Return the map from path to content hash of a watermark.

    Return an empty map for ``None`` and for text that is not a watermark of
    this adapter. Then each current file is new.
    """
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(data, dict) or data.get("version") != WATERMARK_VERSION:
        return {}
    files = data.get("files")
    if not isinstance(files, dict):
        return {}
    if not all(isinstance(key, str) and isinstance(value, str) for key, value in files.items()):
        return {}
    return dict(files)


def format_watermark(files: dict[str, str]) -> str:
    """Return the watermark text of a map from path to content hash."""
    data = {"version": WATERMARK_VERSION, "files": files}
    return json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _is_below(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory + "/")


class RepositoryMemoryAdapter(SourceAdapter):
    """Read the memory directory of the repository."""

    name = SOURCE_NAME

    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        delta = self.collect_delta(context)
        return list(delta.records), delta.coverage, delta.watermark

    def collect_delta(self, context: SourceContext) -> MemoryDelta:
        """Read the memory directory and compare it with the watermark."""
        if not context.config.sources.repository_memory:
            coverage = Coverage(source=self.name, status="disabled", reason=REASON_DISABLED)
            return MemoryDelta(records=(), coverage=coverage, watermark=context.watermark)

        directory = context.config.repository.memory_directory
        try:
            real_root = os.path.realpath(context.repo.root)
            start = pathsafe.resolve_inside(real_root, directory)
        except DreamError as error:
            return self._failed(context, str(error))
        if not os.path.lexists(start):
            return self._finish(context, {}, [], [], [], reason=REASON_NO_DIRECTORY)
        if not os.path.isdir(start):
            return self._failed(context, "the memory path is not a directory")

        records: list[Record] = []
        unread: list[pathsafe.Skipped] = []
        skipped: list[pathsafe.Skipped] = []
        try:
            for path in pathsafe.walk_text_files(real_root, directory, skipped=skipped):
                locator = Path(os.path.relpath(path, real_root)).as_posix()
                try:
                    content = path.read_bytes().decode("utf-8")
                except OSError:
                    unread.append(pathsafe.Skipped(locator, pathsafe.REASON_UNREADABLE))
                    continue
                except UnicodeDecodeError:
                    unread.append(pathsafe.Skipped(locator, REASON_NOT_UTF8))
                    continue
                records.append(
                    Record.create(
                        source=self.name,
                        trust=TRUST,
                        clone_id=context.repo.clone_id,
                        locator=locator,
                        content=content,
                    )
                )
        except DreamError as error:
            return self._failed(context, str(error))

        excluded = [entry for entry in skipped if entry.reason in _EXCLUDED_REASONS]
        unread.extend(entry for entry in skipped if entry.reason not in _EXCLUDED_REASONS)
        current = {record.locator: record.content_hash for record in records}
        return self._finish(context, current, records, excluded, unread)

    def _failed(self, context: SourceContext, reason: str) -> MemoryDelta:
        coverage = Coverage(source=self.name, status="failed", reason=reason)
        return MemoryDelta(records=(), coverage=coverage, watermark=context.watermark)

    def _finish(
        self,
        context: SourceContext,
        current: dict[str, str],
        records: list[Record],
        excluded: list[pathsafe.Skipped],
        unread: list[pathsafe.Skipped],
        reason: str = "",
    ) -> MemoryDelta:
        earlier = parse_watermark(context.watermark)
        changed = tuple(path for path, digest in current.items() if earlier.get(path) != digest)

        # A path that the adapter could not read is not a deleted path. Its
        # earlier hash stays in the watermark, so that a later read can tell
        # if the file changed.
        unread_paths = [entry.path for entry in unread]
        kept = {
            path: digest
            for path, digest in earlier.items()
            if path not in current and any(_is_below(path, bad) for bad in unread_paths)
        }
        deleted = tuple(sorted(path for path in earlier if path not in current and path not in kept))

        files = {**kept, **current}
        if context.watermark is not None and files == earlier:
            watermark: str | None = context.watermark
        else:
            watermark = format_watermark(files)

        status = "complete"
        if unread:
            status = "partial"
            counts: dict[str, int] = {}
            for entry in unread:
                counts[entry.reason] = counts.get(entry.reason, 0) + 1
            reason = "not read: " + ", ".join(f"{count} {name}" for name, count in sorted(counts.items()))
        coverage = Coverage(
            source=self.name,
            status=status,
            reason=reason,
            found=len(records) + len(excluded) + len(unread),
            read=len(records),
            excluded=len(excluded),
        )
        return MemoryDelta(
            records=tuple(records),
            coverage=coverage,
            watermark=watermark,
            changed=changed,
            deleted=deleted,
            unread=tuple(sorted(unread_paths)),
        )


ADAPTER = RepositoryMemoryAdapter()
