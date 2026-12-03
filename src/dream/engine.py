"""Run and phase state machine, run artifacts and the manifest.

A run has one row in the state store and one directory `state_dir()/runs/<run id>/`.
The directory holds the artifacts: `snapshot.json`, `chunks.json`, `requests-<phase>.json`,
`results-<phase>.json` and `manifest.json`. Each file is private to the user.

Rules of this module:

- One table gives the permitted transitions of each kind of state. Any other transition
  raises `DreamError`.
- An artifact is written to a temporary name and then moved with `os.replace`.
- An artifact is written before the related state changes in the database. Thus a process
  that stops between the two writes leaves a file that a new process can use.
- `next_step()` reads only the database and the artifacts. A new process can continue a run
  at any point.
- A phase cannot start until the results of the phase before it are stored and parsed.

This module does not take a lock. The caller holds the repository lock (`dream.locks`) while
it changes a run.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, NamedTuple

from dream import userdirs
from dream.errors import DreamError
from dream.state import DuplicateError, StateStore

MANIFEST_VERSION = 1
RUNS_DIR = "runs"

# ----- run states

PREPARED = "prepared"
SUBMITTED = "submitted"
RUNNING = "running"
PARTIALLY_COMPLETED = "partially_completed"
FAILED = "failed"
EXPIRED = "expired"
CANCELLED = "cancelled"
VALIDATING = "validating"
READY_FOR_REVIEW = "ready_for_review"
STALE = "stale"
APPLIED = "applied"

RUN_TRANSITIONS: dict[str, frozenset[str]] = {
    PREPARED: frozenset({SUBMITTED, RUNNING, FAILED, CANCELLED}),
    SUBMITTED: frozenset({RUNNING, PARTIALLY_COMPLETED, FAILED, EXPIRED, CANCELLED}),
    RUNNING: frozenset({SUBMITTED, PARTIALLY_COMPLETED, VALIDATING, FAILED, EXPIRED, CANCELLED}),
    PARTIALLY_COMPLETED: frozenset({SUBMITTED, RUNNING, VALIDATING, FAILED, EXPIRED, CANCELLED}),
    VALIDATING: frozenset({READY_FOR_REVIEW, FAILED, STALE, CANCELLED}),
    READY_FOR_REVIEW: frozenset({VALIDATING, APPLIED, STALE}),
    FAILED: frozenset(),
    EXPIRED: frozenset(),
    CANCELLED: frozenset(),
    STALE: frozenset(),
    APPLIED: frozenset(),
}
"""The permitted transitions of a run: state -> the states that can follow it."""

RUN_STATES = tuple(RUN_TRANSITIONS)
FINAL_RUN_STATES = frozenset(state for state, after in RUN_TRANSITIONS.items() if not after)
ACTIVE_RUN_STATES = frozenset({PREPARED, SUBMITTED, RUNNING, PARTIALLY_COMPLETED})
"""The states in which the phases of a run can do work."""

# ----- phases and phase states

PHASES = ("extract", "consolidate", "critique")

PHASE_PENDING = "pending"
PHASE_SUBMITTED = "submitted"
PHASE_RUNNING = "running"
PHASE_RESULTS_STORED = "results_stored"
PHASE_PARSED = "parsed"
PHASE_FAILED = "failed"
PHASE_EXPIRED = "expired"
PHASE_CANCELLED = "cancelled"

PHASE_TRANSITIONS: dict[str, frozenset[str]] = {
    PHASE_PENDING: frozenset({PHASE_SUBMITTED, PHASE_RUNNING, PHASE_FAILED, PHASE_CANCELLED}),
    PHASE_SUBMITTED: frozenset(
        {PHASE_RUNNING, PHASE_RESULTS_STORED, PHASE_FAILED, PHASE_EXPIRED, PHASE_CANCELLED}
    ),
    PHASE_RUNNING: frozenset(
        {PHASE_RESULTS_STORED, PHASE_FAILED, PHASE_EXPIRED, PHASE_CANCELLED}
    ),
    PHASE_RESULTS_STORED: frozenset({PHASE_PARSED, PHASE_FAILED}),
    PHASE_PARSED: frozenset(),
    PHASE_FAILED: frozenset({PHASE_PENDING}),
    PHASE_EXPIRED: frozenset({PHASE_PENDING}),
    PHASE_CANCELLED: frozenset(),
}
"""The permitted transitions of a phase. `failed` and `expired` can go back to `pending`."""

PHASE_STATES = tuple(PHASE_TRANSITIONS)

# ----- request states (separate from the phase states)

REQUEST_PENDING = "pending"
REQUEST_SUBMITTED = "submitted"
REQUEST_SUCCEEDED = "succeeded"
REQUEST_FAILED = "failed"
REQUEST_EXPIRED = "expired"
REQUEST_CANCELLED = "cancelled"

REQUEST_TRANSITIONS: dict[str, frozenset[str]] = {
    REQUEST_PENDING: frozenset(
        {REQUEST_SUBMITTED, REQUEST_SUCCEEDED, REQUEST_FAILED, REQUEST_CANCELLED}
    ),
    REQUEST_SUBMITTED: frozenset(
        {REQUEST_SUCCEEDED, REQUEST_FAILED, REQUEST_EXPIRED, REQUEST_CANCELLED}
    ),
    REQUEST_SUCCEEDED: frozenset(),
    REQUEST_FAILED: frozenset({REQUEST_PENDING}),
    REQUEST_EXPIRED: frozenset({REQUEST_PENDING}),
    REQUEST_CANCELLED: frozenset(),
}
"""The permitted transitions of one request. `failed` and `expired` can go back to `pending`."""

REQUEST_STATES = tuple(REQUEST_TRANSITIONS)

# ----- actions that `next_step` returns

ACTION_PREPARE = "prepare"
ACTION_BUILD_REQUESTS = "build_requests"
ACTION_SUBMIT = "submit"
ACTION_POLL = "poll"
ACTION_PARSE_RESULTS = "parse_results"
ACTION_RETRY_PHASE = "retry_phase"
ACTION_VALIDATE = "validate"
ACTION_REVIEW = "review"
ACTION_NONE = "none"

# ----- artifact names

SNAPSHOT = "snapshot.json"
CHUNKS = "chunks.json"
MANIFEST = "manifest.json"

_RUN_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{6}")
_HEX = re.compile(r"[0-9a-f]{40,128}")
_MAX_TEXT = 500
"""The longest string that the manifest accepts in a caller value. It keeps raw content out."""


class NextStep(NamedTuple):
    """What a process must do next for a run."""

    action: str
    phase: str | None = None
    reason: str = ""


def new_run_id(now: datetime | None = None) -> str:
    """A run identifier: a UTC time stamp plus 6 random hexadecimal characters."""
    now = now or datetime.now(timezone.utc)
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(3)}"


def runs_dir() -> Path:
    """The directory that holds one directory for each run."""
    return userdirs.state_dir() / RUNS_DIR


def run_dir(run_id: str) -> Path:
    """The artifact directory of one run. An identifier with a wrong form raises `DreamError`."""
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise DreamError(f"the run identifier {run_id!r} does not have the correct form")
    return runs_dir() / run_id


def requests_name(phase: str) -> str:
    return f"requests-{_check_phase(phase)}.json"


def results_name(phase: str) -> str:
    return f"results-{_check_phase(phase)}.json"


def _check_phase(phase: str) -> str:
    if phase not in PHASES:
        raise DreamError(f"{phase!r} is not a phase. The phases are: {', '.join(PHASES)}")
    return phase


def _artifact_names() -> frozenset[str]:
    names = {SNAPSHOT, CHUNKS, MANIFEST}
    for phase in PHASES:
        names.add(requests_name(phase))
        names.add(results_name(phase))
    return frozenset(names)


ARTIFACT_NAMES = _artifact_names()


def _check_transition(kind: str, table: dict[str, frozenset[str]], old: str, new: str) -> None:
    if new not in table:
        raise DreamError(f"{new!r} is not a {kind} state")
    if old not in table or new not in table[old]:
        raise DreamError(f"the {kind} cannot go from the state {old!r} to the state {new!r}")


def _encode(data: Any) -> bytes:
    try:
        text = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise DreamError(f"the artifact data is not JSON data: {exc}") from exc
    return (text + "\n").encode("utf-8")


def _write_private(path: Path, data: bytes) -> None:
    """Write `data` to a temporary name with a private mode, then move it to `path`."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise DreamError(f"cannot write the artifact {path}: {exc}") from exc
    if os.name == "posix":
        os.chmod(path, 0o600)


def _check_small(name: str, value: Any) -> Any:
    """Refuse a manifest value that is not JSON data or that has a long string (raw content)."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > _MAX_TEXT:
            raise DreamError(
                f"the manifest value {name} has a string of more than {_MAX_TEXT} characters. "
                "The manifest does not hold raw content."
            )
        return value
    if isinstance(value, (list, tuple)):
        return [_check_small(name, item) for item in value]
    if isinstance(value, dict):
        return {
            str(_check_small(name, str(key))): _check_small(name, item)
            for key, item in value.items()
        }
    raise DreamError(f"the manifest value {name} is not JSON data")


def _check_hash(name: str, value: Any) -> str:
    if not isinstance(value, str) or not _HEX.fullmatch(value):
        raise DreamError(f"the {name} is not a hexadecimal hash")
    return value


class Run:
    """One run: its row in the state store and its artifact directory.

    Make a new run with `Run.create()`. Continue a run in a new process with `Run.open()`.
    The object holds no state of its own: each method reads the database and the files.
    """

    def __init__(self, store: StateStore, run_id: str):
        self.store = store
        self.run_id = run_id
        self.directory = run_dir(run_id)

    # ----- make and open

    @classmethod
    def create(
        cls,
        store: StateStore,
        *,
        clone_id: str,
        mode: str,
        provider: str | None = None,
        head: str | None = None,
        snapshot_hash: str | None = None,
        worktree_id: str | None = None,
        repo_root: str | None = None,
        models: dict[str, str] | None = None,
        contract_version: str | None = None,
        coverage: Any = None,
        phases: Iterable[str] = PHASES,
        snapshot: Any = None,
        chunks: Any = None,
        run_id: str | None = None,
    ) -> Run:
        """Make the artifact directory, write the first artifacts, then add the run row.

        The run starts in the state `prepared`. `snapshot` and `chunks` are the data of
        `snapshot.json` and `chunks.json`. The caller can also write them later with
        `write_artifact()`.
        """
        phase_list = [_check_phase(phase) for phase in phases]
        if not phase_list or phase_list != [p for p in PHASES if p in phase_list]:
            raise DreamError("the phases of a run must be in the order: " + ", ".join(PHASES))
        base = userdirs.ensure_private(userdirs.ensure_private(userdirs.state_dir()) / RUNS_DIR)
        directory = None
        for _ in range(20):
            candidate = run_id or new_run_id()
            path = run_dir(candidate)
            if path.parent != base:
                raise DreamError("the state directory changed while the run was made")
            try:
                path.mkdir()
            except FileExistsError:
                if run_id:
                    raise DreamError(f"the run {run_id} exists already") from None
                continue
            except OSError as exc:
                raise DreamError(f"cannot make the run directory {path}: {exc}") from exc
            directory = userdirs.ensure_private(path)
            run_id = candidate
            break
        if directory is None or run_id is None:
            raise DreamError("cannot find a free run identifier")
        run = cls(store, run_id)
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "run_id": run_id,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "repository": {
                "clone_id": _check_small("clone_id", clone_id),
                "worktree_id": _check_small("worktree_id", worktree_id),
                "repo_root": _check_small("repo_root", repo_root),
            },
            "head": _check_small("head", head),
            "snapshot_hash": _check_small("snapshot_hash", snapshot_hash),
            "mode": _check_small("mode", mode),
            "provider": _check_small("provider", provider),
            "models": _check_small("models", dict(models or {})),
            "contract_version": _check_small("contract_version", contract_version),
            "coverage": _check_small("coverage", coverage),
            "phases": phase_list,
            "artifacts": {},
            "approvals": [],
            "applied_files": [],
        }
        if snapshot is not None:
            _write_private(directory / SNAPSHOT, _encode(snapshot))
        if chunks is not None:
            _write_private(directory / CHUNKS, _encode(chunks))
        run._write_manifest(manifest)
        # The files are complete. Only now does the run become visible in the database.
        store.create_run(
            clone_id=clone_id,
            mode=mode,
            worktree_id=worktree_id,
            repo_root=repo_root,
            provider=provider,
            head=head,
            snapshot_hash=snapshot_hash,
            state=PREPARED,
            run_id=run_id,
        )
        return run

    @classmethod
    def open(cls, store: StateStore, run_id: str) -> Run:
        """Open a run that is in the database. An unknown run raises `DreamError`."""
        run = cls(store, run_id)
        run.row()
        return run

    # ----- the run row

    def row(self) -> dict[str, Any]:
        row = self.store.get_run(self.run_id)
        if row is None:
            raise DreamError(f"the state database has no run {self.run_id}")
        return row

    @property
    def state(self) -> str:
        return self.row()["state"]

    def transition(self, new_state: str) -> None:
        """Change the state of the run. A transition that the table does not permit raises."""
        old = self.state
        _check_transition("run", RUN_TRANSITIONS, old, new_state)
        if new_state == VALIDATING:
            for phase in self.phases():
                if self.phase_state(phase) != PHASE_PARSED:
                    raise DreamError(
                        f"the run cannot go to the state {VALIDATING!r}: "
                        f"the results of the phase {phase} are not stored and parsed"
                    )
        self.store.set_run_state(self.run_id, new_state, finished=new_state in FINAL_RUN_STATES)

    # ----- artifacts

    def artifact_path(self, name: str) -> Path:
        if name not in ARTIFACT_NAMES:
            raise DreamError(f"{name!r} is not an artifact name of a run")
        return self.directory / name

    def has_artifact(self, name: str) -> bool:
        return self.artifact_path(name).is_file()

    def write_artifact(self, name: str, data: Any) -> str:
        """Write one artifact and record its hash in the manifest. Return the SHA-256 hash.

        The move with `os.replace` makes the write atomic. This method changes no state in
        the database.
        """
        if name == MANIFEST:
            raise DreamError("the manifest is written by the engine only")
        path = self.artifact_path(name)
        if not self.directory.is_dir():
            raise DreamError(f"the run directory {self.directory} does not exist")
        encoded = _encode(data)
        _write_private(path, encoded)
        self._write_manifest(self._load_manifest())
        return hashlib.sha256(encoded).hexdigest()

    def read_artifact(self, name: str) -> Any:
        """Read and parse one artifact. A file that is absent or not JSON raises `DreamError`."""
        path = self.artifact_path(name)
        try:
            return json.loads(path.read_bytes().decode("utf-8"))
        except FileNotFoundError:
            raise DreamError(f"the run {self.run_id} has no artifact {name}") from None
        except (OSError, ValueError) as exc:
            raise DreamError(f"cannot read the artifact {path}: {exc}") from exc

    def _readable(self, name: str) -> bool:
        try:
            self.read_artifact(name)
        except DreamError:
            return False
        return True

    # ----- manifest

    def _load_manifest(self) -> dict[str, Any]:
        data = self.read_artifact(MANIFEST)
        if not isinstance(data, dict) or data.get("run_id") != self.run_id:
            raise DreamError(f"the manifest of the run {self.run_id} is not valid")
        return data

    def _write_manifest(self, manifest: dict[str, Any]) -> None:
        """Compute the hash of each artifact file again, then write the manifest."""
        artifacts: dict[str, dict[str, Any]] = {}
        for name in sorted(ARTIFACT_NAMES - {MANIFEST}):
            path = self.directory / name
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise DreamError(f"cannot read the artifact {path}: {exc}") from exc
            artifacts[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        manifest["artifacts"] = artifacts
        _write_private(self.directory / MANIFEST, _encode(manifest))

    def manifest(self) -> dict[str, Any]:
        """The audit record of the run."""
        return self._load_manifest()

    def phases(self) -> list[str]:
        """The phases of this run, in order."""
        phases = self._load_manifest().get("phases")
        if not isinstance(phases, list) or not phases or any(p not in PHASES for p in phases):
            raise DreamError(f"the manifest of the run {self.run_id} has no valid list of phases")
        return list(phases)

    def record_approvals(self, approvals: Iterable[dict[str, Any]]) -> None:
        """Add the approvals of the user to the manifest. Each one is a small JSON object."""
        manifest = self._load_manifest()
        items = [_check_small("approvals", dict(item)) for item in approvals]
        manifest["approvals"] = list(manifest.get("approvals") or []) + items
        self._write_manifest(manifest)

    def record_applied(self, path: str, before_hash: str | None, after_hash: str | None) -> None:
        """Add the before hash and the after hash of one applied file to the manifest.

        `before_hash` is None for a file that the run made. `after_hash` is None for a file
        that the run deleted.
        """
        entry = {
            "path": _check_small("path", path),
            "before": None if before_hash is None else _check_hash("before hash", before_hash),
            "after": None if after_hash is None else _check_hash("after hash", after_hash),
        }
        manifest = self._load_manifest()
        manifest["applied_files"] = list(manifest.get("applied_files") or []) + [entry]
        self._write_manifest(manifest)

    # ----- phases

    def phase_state(self, phase: str) -> str | None:
        """The state of a phase, or None when the phase did not start."""
        row = self.store.get_phase(self.run_id, _check_phase(phase))
        return row["state"] if row is not None else None

    def _upstream(self, phase: str) -> str | None:
        phases = self.phases()
        if phase not in phases:
            raise DreamError(f"the run {self.run_id} does not have the phase {phase}")
        index = phases.index(phase)
        return phases[index - 1] if index else None

    def check_upstream(self, phase: str) -> None:
        """Raise `DreamError` unless the results of the phase before `phase` are stored and parsed."""
        upstream = self._upstream(_check_phase(phase))
        if upstream is None:
            return
        if self.phase_state(upstream) != PHASE_PARSED or not self._readable(results_name(upstream)):
            raise DreamError(
                f"the phase {phase} cannot start: "
                f"the results of the phase {upstream} are not stored and parsed"
            )

    def start_phase(self, phase: str, requests: Any, request_ids: Iterable[str] = ()) -> None:
        """Store the requests of a phase, then add the phase in the state `pending`.

        `requests` is the data of `requests-<phase>.json`. `request_ids` are the identifiers
        of the request rows to add. A phase in the state `failed` or `expired` starts again.
        A second call after a stop is safe when the phase row was not written.
        """
        _check_phase(phase)
        run_state = self.state
        if run_state not in ACTIVE_RUN_STATES:
            raise DreamError(f"a phase cannot start while the run is in the state {run_state!r}")
        self.check_upstream(phase)
        old = self.phase_state(phase)
        if old is not None:
            _check_transition("phase", PHASE_TRANSITIONS, old, PHASE_PENDING)
        self.write_artifact(requests_name(phase), requests)
        for request_id in request_ids:
            try:
                self.store.add_request(self.run_id, phase, request_id, state=REQUEST_PENDING)
            except DuplicateError:
                pass
        if old is None:
            self.store.add_phase(self.run_id, phase, state=PHASE_PENDING)
        else:
            self.store.update_phase(self.run_id, phase, state=PHASE_PENDING, error=None)

    def set_phase_state(
        self, phase: str, new_state: str, *, batch_id: str | None = None, error: str | None = None
    ) -> None:
        """Change the state of a phase that started. Use `store_results()` and `mark_parsed()`
        for the states `results_stored` and `parsed`."""
        old = self.phase_state(phase)
        if old is None:
            raise DreamError(f"the phase {phase} of the run {self.run_id} did not start")
        _check_transition("phase", PHASE_TRANSITIONS, old, new_state)
        if new_state in (PHASE_RESULTS_STORED, PHASE_PARSED) and not self._readable(
            results_name(phase)
        ):
            raise DreamError(
                f"the phase {phase} cannot go to the state {new_state!r}: its results are not stored"
            )
        values: dict[str, Any] = {"state": new_state}
        if batch_id is not None:
            values["batch_id"] = batch_id
        if error is not None:
            values["error"] = error
        finished = not PHASE_TRANSITIONS[new_state] or new_state in (PHASE_FAILED, PHASE_EXPIRED)
        self.store.update_phase(self.run_id, phase, finished=finished, **values)

    def store_results(self, phase: str, results: Any) -> None:
        """Write `results-<phase>.json`, then set the phase to `results_stored`.

        A second call while the phase is `results_stored` replaces the file.
        """
        old = self.phase_state(phase)
        if old is None:
            raise DreamError(f"the phase {phase} of the run {self.run_id} did not start")
        if old != PHASE_RESULTS_STORED:
            _check_transition("phase", PHASE_TRANSITIONS, old, PHASE_RESULTS_STORED)
        self.write_artifact(results_name(phase), results)
        if old != PHASE_RESULTS_STORED:
            self.store.update_phase(self.run_id, phase, state=PHASE_RESULTS_STORED)

    def mark_parsed(self, phase: str) -> Any:
        """Parse the stored results of a phase and set the phase to `parsed`. Return the results.

        The phase can be `submitted` or `running` when a process stopped after it wrote the
        results file and before it changed the database.
        """
        old = self.phase_state(phase)
        if old is None:
            raise DreamError(f"the phase {phase} of the run {self.run_id} did not start")
        if old != PHASE_RESULTS_STORED:
            _check_transition("phase", PHASE_TRANSITIONS, old, PHASE_RESULTS_STORED)
        results = self.read_artifact(results_name(phase))
        if old != PHASE_RESULTS_STORED:
            self.store.update_phase(self.run_id, phase, state=PHASE_RESULTS_STORED)
        if phase == self.phases()[-1]:
            # The results of the last phase are stored and parsed. Only now do the
            # watermarks move. A process that stops after this write and before the
            # next one leaves an unfinished run, and the next start continues it.
            self.save_watermarks()
        self.store.update_phase(self.run_id, phase, state=PHASE_PARSED, finished=True)
        return results

    # ----- watermarks

    def save_watermarks(self) -> bool:
        """Save the watermarks of the snapshot of this run. Return False when there are none.

        This is the one place that moves a watermark. `mark_parsed()` calls it when the
        results of the last phase are stored and parsed. A run that fails, expires or is
        cancelled before that point does not move a watermark. The watermarks move when the
        results are stored, not when the user applies them: a run that waits for review is
        not sent again.

        A run whose `snapshot.json` does not come from `orchestrator.start` (it has no
        versions, files or watermarks) has nothing to save.
        """
        if not self.has_artifact(SNAPSHOT):
            return False
        data = self.read_artifact(SNAPSHOT)
        if not isinstance(data, dict):
            return False
        versions, files, marks = data.get("versions"), data.get("files"), data.get("watermarks")
        if not (isinstance(versions, dict) and isinstance(files, dict) and isinstance(marks, dict)):
            return False
        clone_id = self.row()["clone_id"]
        if data.get("clone_id", clone_id) != clone_id:
            raise DreamError(f"the snapshot of the run {self.run_id} is for a different clone")
        if not all(isinstance(value, dict) for value in files.values()):
            raise DreamError(f"the snapshot of the run {self.run_id} has file hashes that are not valid")
        if not all(isinstance(value, str) for value in marks.values()):
            raise DreamError(f"the snapshot of the run {self.run_id} has watermarks that are not valid")

        from dream import snapshot as snapshot_module  # a late import: snapshot loads the adapters

        taken = snapshot_module.Snapshot(
            clone_id=clone_id,
            head=str(data.get("head") or ""),
            files=files,
            coverage=(),
            watermarks=marks,
            versions=versions,
        )
        snapshot_module.save_watermarks(self.store, taken, run_id=self.run_id)
        return True

    # ----- requests

    def request_state(self, request_id: str) -> str | None:
        row = self.store.get_request(self.run_id, request_id)
        return row["state"] if row is not None else None

    def set_request_state(self, request_id: str, new_state: str, **values: Any) -> None:
        """Change the state of one request. `values` are other columns of `update_request`."""
        old = self.request_state(request_id)
        if old is None:
            raise DreamError(f"the run {self.run_id} has no request {request_id}")
        _check_transition("request", REQUEST_TRANSITIONS, old, new_state)
        self.store.update_request(self.run_id, request_id, state=new_state, **values)

    # ----- what to do next

    def next_step(self) -> NextStep:
        return next_step(self)


def next_step(run: Run) -> NextStep:
    """What to do next for the run. This function reads only the database and the artifacts."""
    state = run.state
    if state in FINAL_RUN_STATES:
        return NextStep(ACTION_NONE, None, f"the run is in the final state {state}")
    if state == READY_FOR_REVIEW:
        return NextStep(ACTION_REVIEW, None, "the run waits for the review of the user")
    if state == VALIDATING:
        return NextStep(ACTION_VALIDATE, None, "the validation did not finish")
    if state not in ACTIVE_RUN_STATES:
        raise DreamError(f"the run {run.run_id} has the unknown state {state!r}")
    for name in (SNAPSHOT, CHUNKS):
        if not run._readable(name):
            return NextStep(ACTION_PREPARE, None, f"the artifact {name} is not stored")
    for phase in run.phases():
        phase_state = run.phase_state(phase)
        if phase_state == PHASE_PARSED and run._readable(results_name(phase)):
            continue
        if phase_state is None:
            return NextStep(ACTION_BUILD_REQUESTS, phase, "the phase did not start")
        if phase_state == PHASE_PENDING:
            if not run._readable(requests_name(phase)):
                return NextStep(ACTION_BUILD_REQUESTS, phase, "the requests are not stored")
            return NextStep(ACTION_SUBMIT, phase, "the requests are stored and not sent")
        if phase_state in (PHASE_SUBMITTED, PHASE_RUNNING):
            if run._readable(results_name(phase)):
                return NextStep(
                    ACTION_PARSE_RESULTS, phase, "the results are stored and the state is old"
                )
            return NextStep(ACTION_POLL, phase, "the provider did not give all results")
        if phase_state == PHASE_RESULTS_STORED:
            if not run._readable(results_name(phase)):
                return NextStep(ACTION_POLL, phase, "the results file is absent or damaged")
            return NextStep(ACTION_PARSE_RESULTS, phase, "the results are stored and not parsed")
        if phase_state in (PHASE_FAILED, PHASE_EXPIRED):
            return NextStep(ACTION_RETRY_PHASE, phase, f"the phase is in the state {phase_state}")
        if phase_state == PHASE_CANCELLED:
            return NextStep(ACTION_NONE, phase, "the phase is cancelled")
        raise DreamError(
            f"the phase {phase} of the run {run.run_id} has a state that cannot continue: "
            f"{phase_state!r}"
        )
    return NextStep(ACTION_VALIDATE, None, "the results of all phases are stored and parsed")
