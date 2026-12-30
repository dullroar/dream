"""Take a snapshot of all sources and find what changed since the last dream.

``take`` runs each source adapter that the configuration permits. It returns
a ``Snapshot``: HEAD, the hash of each file that a record came from, the
coverage of each source, the new watermark of each source and the versions.

The delta is the list of records that are new or changed against the stored
watermarks, plus the deleted paths. A changed version (record schema, prompts,
output schemas or policy-relevant configuration) puts all records in scope.

The snapshot keeps its own watermark in the state store, with the source name
``snapshot``. It holds the versions and the file hashes of the last dream that
completed. ``take`` only reads the state store. The caller saves the
watermarks (``save_watermarks``) after the dream completes.

This module makes no model call and no network call.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from dream import adapters, records
from dream.adapters.base import SourceContext
from dream.config import Config
from dream.errors import DreamError
from dream.records import Coverage, Record
from dream.repo_identity import RepoIdentity
from dream.state import StateStore

#: The source name of the watermark that this module owns. No adapter has this name.
SNAPSHOT_SOURCE = "snapshot"
SNAPSHOT_WATERMARK_VERSION = 1

REASON_NOT_IMPLEMENTED = "adapter not implemented"
REASON_DISABLED = "the configuration turns this source off"

#: The value of a version that no later step has supplied.
VERSION_NOT_SET = "not-set"

# A module whose source has exactly one configuration key in ``sources``.
# An adapter with no entry here reads the configuration itself.
_SOURCE_KEYS = {
    "repository_memory": "repository_memory",
    "git_history": "git",
    "claude_code": "claude_code",
    "codex": "codex",
    "copilot": "copilot",
}

# The configuration values that change what the tool reads, what it sends or
# what the model must decide. A change of one of them makes the earlier
# result invalid. A cost limit or a retention time is not in this list.
_POLICY_KEYS = (
    ("models", "provider"),
    ("models", "extraction"),
    ("models", "consolidation"),
    ("repository", "memory_directory"),
    ("apply", "allowed_paths"),
    ("repository", "include_session_history"),
    ("safety", "filter_secrets"),
    ("safety", "cross_repository_context"),
    ("escalation", "on_conflict"),
    ("escalation", "on_missing_evidence"),
    ("escalation", "high_risk_actions"),
)


def canonical_json(data: Any) -> str:
    """Return the canonical JSON text of the data: sorted keys, no whitespace, ASCII."""
    return json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _sha256(data: Any) -> str:
    return hashlib.sha256(canonical_json(data).encode("ascii")).hexdigest()


def default_versions() -> dict[str, Any]:
    """Return the versions that this module knows without the prompt files.

    The caller that has the prompts and the output schemas gives its own
    function to ``take``. That function returns the same keys.
    """
    return {
        "record_schema": records.SCHEMA_VERSION,
        "prompts": VERSION_NOT_SET,
        "output_schemas": VERSION_NOT_SET,
    }


def policy_config_hash(config: Config) -> str:
    """Return the hash of the policy-relevant configuration values."""
    values: dict[str, Any] = {}
    sources = getattr(config, "sources", None)
    if sources is not None and dataclasses.is_dataclass(sources):
        for item in dataclasses.fields(sources):
            values[f"sources.{item.name}"] = getattr(sources, item.name)
    for section, name in _POLICY_KEYS:
        value = getattr(getattr(config, section, None), name, None)
        values[f"{section}.{name}"] = list(value) if isinstance(value, tuple) else value
    return _sha256(values)


@dataclass(frozen=True)
class Delta:
    """What changed since the last dream that completed.

    ``records`` has the records that are new or changed. ``deleted`` has the
    paths that the last dream saw and that are not in the repository now.
    """

    records: tuple[Record, ...] = ()
    deleted: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not self.records and not self.deleted


@dataclass(frozen=True)
class Snapshot:
    """The state of all sources of one repository at one time.

    ``files`` maps a source to a map from the locator (a path, a commit or a
    session) to the hash of the records that came from it. ``coverage`` has
    one report for each adapter module, in the fixed order of the modules.
    ``watermarks`` has the new watermark of each source that has one.
    ``versions`` has the record schema version, the prompt version, the output
    schema version and the hash of the policy-relevant configuration.
    ``changed_versions`` names the versions that differ from the last dream.
    """

    clone_id: str
    head: str
    files: Mapping[str, Mapping[str, str]]
    coverage: tuple[Coverage, ...]
    watermarks: Mapping[str, str]
    versions: Mapping[str, Any]
    records: tuple[Record, ...] = ()
    delta: Delta = Delta()
    changed_versions: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the data that identifies the snapshot. It has no record content."""
        return {
            "clone_id": self.clone_id,
            "head": self.head,
            "files": {source: dict(files) for source, files in self.files.items()},
            "coverage": [report.to_dict() for report in self.coverage],
            "watermarks": dict(self.watermarks),
            "versions": dict(self.versions),
        }

    @property
    def snapshot_hash(self) -> str:
        """The SHA-256 of the canonical JSON form of ``to_dict()``."""
        return _sha256(self.to_dict())

    @property
    def has_relevant_change(self) -> bool:
        """False when the delta is empty and no version changed."""
        return bool(self.changed_versions) or not self.delta.is_empty

    @property
    def snapshot_watermark(self) -> str:
        """The watermark of this module: the versions and the file hashes."""
        data = {
            "version": SNAPSHOT_WATERMARK_VERSION,
            "versions": dict(self.versions),
            "files": {source: dict(files) for source, files in self.files.items()},
        }
        return canonical_json(data)

    def watermarks_to_save(self) -> dict[str, str]:
        """Return all watermarks to save after the dream completes."""
        return {**self.watermarks, SNAPSHOT_SOURCE: self.snapshot_watermark}


def save_watermarks(store: StateStore, snapshot: Snapshot, *, run_id: str | None = None) -> None:
    """Save the watermarks of a snapshot. Call this only after the dream completes."""
    for source, value in snapshot.watermarks_to_save().items():
        store.set_watermark(snapshot.clone_id, source, value, run_id=run_id)


def _parse_snapshot_watermark(text: str | None) -> tuple[dict[str, Any] | None, dict[str, dict[str, str]]]:
    """Return (versions, files) of a stored watermark. The versions are ``None`` for text that is not valid."""
    if not text:
        return None, {}
    try:
        data = json.loads(text)
    except ValueError:
        return None, {}
    if not isinstance(data, dict) or data.get("version") != SNAPSHOT_WATERMARK_VERSION:
        return None, {}
    versions, files = data.get("versions"), data.get("files")
    if not isinstance(versions, dict) or not isinstance(files, dict):
        return None, {}
    if not all(isinstance(value, dict) for value in files.values()):
        return None, {}
    return versions, files


def _file_hashes(source_records: list[Record]) -> dict[str, str]:
    """Return a map from the locator to the hash of the records that came from it."""
    parts: dict[str, list[list[Any]]] = {}
    for record in source_records:
        parts.setdefault(record.locator, []).append([record.start, record.end, record.content_hash])
    return {locator: _sha256(sorted(items)) for locator, items in sorted(parts.items())}


def _permitted(module: str, config: Config) -> bool:
    key = _SOURCE_KEYS.get(module)
    if key is None:
        return True
    return bool(getattr(getattr(config, "sources", None), key, True))


def _for_store(adapter: Any, store: StateStore) -> Any:
    """Return an adapter that reads the state database of ``store``.

    The adapter for the earlier dreams reads a state database. It must read
    the same database as the caller, not a different default location.
    """
    if hasattr(adapter, "state_directory") and getattr(adapter, "state_directory") is None:
        return type(adapter)(state_directory=Path(store.path).parent)
    return adapter


def take(
    identity: RepoIdentity,
    config: Config,
    store: StateStore,
    home: Path,
    versions: Callable[[], Mapping[str, Any]] = default_versions,
) -> Snapshot:
    """Run the adapters and return the snapshot of the repository.

    ``versions`` is a function that returns the versions of the record
    schema, the prompts and the output schemas. This function adds the hash
    of the policy-relevant configuration with the key ``config``.

    The function reads the stored watermarks. It does not write them.
    """
    current_versions = dict(versions())
    current_versions["config"] = policy_config_hash(config)

    stored = store.list_watermarks(identity.clone_id)
    stored_versions, stored_files = _parse_snapshot_watermark(stored.get(SNAPSHOT_SOURCE))
    adapter_marks = {name: value for name, value in stored.items() if name != SNAPSHOT_SOURCE}

    if stored_versions is None:
        # No earlier snapshot. If a source has a watermark, the versions of
        # that dream are not known: all records are in scope.
        changed_versions = tuple(sorted(current_versions)) if adapter_marks else ()
    else:
        names = set(current_versions) | set(stored_versions)
        changed_versions = tuple(
            sorted(name for name in names if current_versions.get(name) != stored_versions.get(name))
        )
    all_in_scope = bool(changed_versions)

    found, missing = adapters.load_adapters()
    coverage: list[Coverage] = []
    all_records: list[Record] = []
    delta_records: list[Record] = []
    deleted: set[str] = set()
    files: dict[str, dict[str, str]] = {}
    watermarks: dict[str, str] = {}

    for module in adapters.ADAPTER_MODULES:
        earlier_mark = adapter_marks.get(module)
        if module in missing or module not in found:
            coverage.append(Coverage(source=module, status="unavailable", reason=REASON_NOT_IMPLEMENTED))
            if earlier_mark is not None:
                watermarks[module] = earlier_mark
            continue
        adapter = _for_store(found[module], store)
        source = getattr(adapter, "name", "") or module
        if not _permitted(module, config):
            coverage.append(Coverage(source=source, status="disabled", reason=REASON_DISABLED))
            if earlier_mark is not None:
                watermarks[module] = earlier_mark
            continue

        with_delta = hasattr(adapter, "collect_delta")
        # An adapter with ``collect_delta`` returns all current records. A
        # different adapter can return only the new records, so it gets no
        # watermark when all records must be in scope.
        mark = earlier_mark if (with_delta or not all_in_scope) else None
        context = SourceContext(repo=identity, config=config, home=Path(home), watermark=mark)
        changed: set[str] | None = None
        try:
            if with_delta:
                result = adapter.collect_delta(context)
                source_records = list(result.records)
                report, new_mark = result.coverage, result.watermark
                changed = set(result.changed)
                deleted.update(result.deleted)
            else:
                source_records, report, new_mark = adapter.collect(context)
                source_records = list(source_records)
        except (DreamError, OSError, ValueError) as error:
            coverage.append(Coverage(source=source, status="failed", reason=f"the adapter failed: {error}"))
            if earlier_mark is not None:
                watermarks[module] = earlier_mark
            continue

        coverage.append(report)
        if new_mark is None and report.status != "complete":
            # The adapter did not read the source. Keep the earlier watermark.
            new_mark = earlier_mark
        if new_mark is not None:
            watermarks[module] = new_mark
        hashes = _file_hashes(source_records)
        if hashes:
            files[module] = hashes
        all_records.extend(source_records)

        if all_in_scope:
            delta_records.extend(source_records)
        elif changed is not None:
            delta_records.extend(record for record in source_records if record.locator in changed)
        else:
            earlier_hashes = stored_files.get(module, {})
            delta_records.extend(
                record for record in source_records if earlier_hashes.get(record.locator) != hashes[record.locator]
            )

    return Snapshot(
        clone_id=identity.clone_id,
        head=identity.head,
        files=files,
        coverage=tuple(coverage),
        watermarks=watermarks,
        versions=current_versions,
        records=tuple(all_records),
        delta=Delta(records=tuple(delta_records), deleted=tuple(sorted(deleted))),
        changed_versions=changed_versions,
    )
