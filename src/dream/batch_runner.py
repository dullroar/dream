"""The batch mode: submit the phases of a run with the Batch API and collect the results.

The batch mode uses the same phases and the same requests as the immediate mode
(``phases`` and ``request_builder``). Only the transport is different.

- ``submit_phase`` stores the batch label and the time first, then calls
  ``provider.submit_batch``, then stores the batch identifier.
- ``advance`` (and ``collect``) reads the state of each open batch, gives the
  results to ``phases.accept_results`` by request identifier, submits the
  retries and the next phase, and validates the actions after the last phase.

Rules of this module:

- It never calls ``provider.send``. There is no code path from the batch mode
  to a standard request.
- A submit whose result is not known (``AmbiguousSubmitError``) is not
  submitted again until ``provider.find_batch`` says ``none``. For the answer
  ``uncertain`` the tool stops and submits nothing.
- A second ``collect`` for the same state changes nothing and submits nothing.
- All state is in the run: the database, the artifacts and the batch ledger
  ``batches.json`` in the run directory. A new process can continue at any point.
- The cost ceiling is checked before each submit.
- The model output is data. It never chooses a request, a path or a command.
"""
from __future__ import annotations

import dataclasses
import json
import subprocess
import time
from contextlib import nullcontext
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Sequence

from dream import budget, engine, locks, phases, policy, pricing, review, validation
from dream.config import Config, load_config
from dream.errors import DreamError, UsageError
from dream.providers.base import (
    BATCH_CANCELLED,
    BATCH_EXPIRED,
    RESULT_EXPIRED,
    AmbiguousSubmitError,
    ModelRequest,
    ModelResult,
    ProviderError,
)

MODE_BATCH = "batch"
LEDGER = "batches.json"
"""The file in the run directory that records each batch of the run."""

# States of one entry of the batch ledger.
ENTRY_SUBMITTING = "submitting"
"""The label and the time are stored. The answer of the provider is not stored."""
ENTRY_UNCONFIRMED = "unconfirmed"
"""The submit was sent and the result is not known (submit not confirmed)."""
ENTRY_SUBMITTED = "submitted"
"""The provider has the batch. The results are not all collected."""
ENTRY_DONE = "done"
"""The batch is final and its results are collected."""
ENTRY_REJECTED = "rejected"
"""The provider refused the submit. It has no batch."""

SUBMIT_NOT_CONFIRMED = "submit not confirmed"
"""The text in the error column of a phase whose submit is not confirmed."""

# What one call of ``advance`` did.
OUTCOME_SUBMITTED = "submitted"
OUTCOME_WAITING = "waiting"
OUTCOME_READY = "ready_for_review"
OUTCOME_FAILED = "failed"
OUTCOME_EXPIRED = "expired"
OUTCOME_CANCELLED = "cancelled"
OUTCOME_FINISHED = "finished"

_PLANNERS = {
    phases.EXTRACT: phases.plan_extract,
    phases.CONSOLIDATE: phases.plan_consolidate,
    phases.CRITIQUE: phases.plan_critique,
}
_UNRESOLVED = (ENTRY_SUBMITTING, ENTRY_UNCONFIRMED)
_SENDABLE = (engine.REQUEST_PENDING, engine.REQUEST_FAILED, engine.REQUEST_EXPIRED)
UNFINISHED_RUN_STATES = engine.ACTIVE_RUN_STATES | {engine.VALIDATING}


class SubmitNotConfirmedError(DreamError):
    """The provider possibly has the batch. The tool does not submit again before it knows."""


class UncertainBatchError(DreamError):
    """``find_batch`` cannot tell if the provider has the batch. The tool submits nothing."""


class RequestLimitError(DreamError):
    """The run has more requests than ``limits.max_batch_requests`` permits."""


@dataclass(frozen=True)
class BatchResult:
    """What one call of ``advance`` did.

    ``outcome`` is one of the ``OUTCOME_*`` values. ``submitted`` is the number
    of batches that this call submitted. ``estimated`` and ``actual`` are the
    costs of the run in US dollars. ``stale`` has the action identifiers whose
    target changed after the submit.
    """

    run_id: str
    state: str
    outcome: str
    submitted: int = 0
    estimated: float = 0.0
    actual: float = 0.0
    validated: tuple[dict[str, Any], ...] = ()
    rejected: tuple[dict[str, Any], ...] = ()
    stale: tuple[str, ...] = ()
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return the result as JSON data. It has the counts of the actions, not their content."""
        return {
            "run_id": self.run_id,
            "state": self.state,
            "outcome": self.outcome,
            "batches_submitted": self.submitted,
            "estimated_cost": self.estimated,
            "actual_cost": self.actual,
            "currency": budget.CEILING_CURRENCY,
            "validated": len(self.validated),
            "rejected": len(self.rejected),
            "stale": list(self.stale),
            "message": self.message,
        }

    def lines(self) -> list[str]:
        """The short result for the user."""
        lines = [
            f"Run: {self.run_id}",
            f"State: {self.state}",
            f"Batches submitted in this call: {self.submitted}.",
            f"Estimated cost: {self.estimated:.4f} {budget.CEILING_CURRENCY}.",
            f"Actual cost from the token usage: {self.actual:.4f} {budget.CEILING_CURRENCY}. "
            "The invoice of the provider is the correct amount.",
        ]
        if self.message:
            lines.append(self.message)
        if self.outcome == OUTCOME_READY:
            lines.append(
                f"Actions: {len(self.validated)} passed the checks, {len(self.rejected)} did not pass. "
                "A human must review each action."
            )
            if self.stale:
                lines.append(
                    f"{len(self.stale)} actions are stale: their target changed after the submit."
                )
        return lines


# ----- the batch ledger


def batch_label(run_id: str, phase: str, number: int) -> str:
    """The deterministic label of a batch: the same run, phase and number give the same label."""
    return f"dream-{run_id}-{phase}-{number}"


def load_ledger(run: engine.Run) -> list[dict[str, Any]]:
    """Return the entries of the batch ledger of the run. A run with no batch has no entry."""
    path = run.directory / LEDGER
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise DreamError(f"cannot read the batch ledger {path}: {exc}") from exc
    entries = data.get("batches") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries):
        raise DreamError(f"the batch ledger {path} is not valid")
    return entries


def _save_ledger(run: engine.Run, entries: list[dict[str, Any]]) -> None:
    # The write is atomic and private, the same as for an artifact.
    engine._write_private(run.directory / LEDGER, engine._encode({"batches": entries}))


def _update_entry(run: engine.Run, label: str, **values: Any) -> dict[str, Any]:
    entries = load_ledger(run)
    for entry in entries:
        if entry["label"] == label:
            entry.update(values)
            _save_ledger(run, entries)
            return entry
    raise DreamError(f"the batch ledger of the run {run.run_id} has no batch {label}")


def phase_entries(run: engine.Run, phase: str, *states: str) -> list[dict[str, Any]]:
    """Return the ledger entries of a phase, optionally only those in one of ``states``."""
    return [e for e in load_ledger(run) if e["phase"] == phase and (not states or e["state"] in states)]


# ----- helpers


def _ctx(run: engine.Run, provider: Any, config: Config | None, table: pricing.PriceTable | None) -> phases.PhaseContext:
    name = getattr(provider, "name", None)
    if not isinstance(name, str) or not name:
        raise UsageError("The provider has no name. The tool cannot check the authorization or the price.")
    row = run.row()
    if row["mode"] != MODE_BATCH:
        raise UsageError(
            f"The run {run.run_id} has the mode '{row['mode']}'. The batch mode does not continue it."
        )
    if row["provider"] and row["provider"] != name:
        raise UsageError(
            f"The run {run.run_id} is a run of the provider '{row['provider']}'. "
            f"The tool does not continue it with the provider '{name}'."
        )
    config = config if config is not None else load_config()
    models = config.models
    if not (models.extraction and models.consolidation):
        stored = run.manifest().get("models") or {}
        config = dataclasses.replace(
            config,
            models=dataclasses.replace(
                models,
                provider=models.provider or name,
                extraction=models.extraction or str(stored.get("extraction") or ""),
                consolidation=models.consolidation or str(stored.get("consolidation") or ""),
            ),
        )
    return phases.PhaseContext(config, name, pricing.MODE_BATCH, table)


def _check_request_limit(run: engine.Run, config: Config) -> None:
    limit = config.limits.max_batch_requests
    count = len(run.store.list_requests(run.run_id))
    if count > limit:
        raise RequestLimitError(
            f"The run {run.run_id} has {count} requests. This is more than limits.max_batch_requests ({limit}). "
            "The tool submitted nothing. Increase the limit in the user configuration and run the command "
            "again, or cancel the run."
        )


def _check_policy(run: engine.Run, name: str) -> None:
    row = run.row()
    policy.check(SimpleNamespace(clone_id=row["clone_id"], root=row["repo_root"] or ""), name)


def _set_run(run: engine.Run, state: str) -> None:
    """Move the run to ``state`` when the table permits it and the run is not there yet."""
    current = run.state
    if current != state and state in engine.RUN_TRANSITIONS.get(current, ()):
        run.transition(state)


def run_costs(run: engine.Run) -> tuple[float, float]:
    """Return the estimated cost and the actual cost of the run, from the state store."""
    estimated = sum(row["estimated"] or 0.0 for row in run.store.list_costs(run.run_id))
    return estimated, budget.spent(run.store, run.run_id)


# ----- submit


def _confirm(run: engine.Run, phase: str, entry: dict[str, Any], batch_id: str) -> None:
    """Record that the provider has the batch. A second call for the same batch is safe."""
    rows = {row["request_id"]: row for row in run.store.list_requests(run.run_id, phase)}
    ids = [rid for rid in entry["request_ids"] if rows.get(rid) and rows[rid]["state"] in _SENDABLE]
    phases.mark_sent(run, phase, ids)
    if run.phase_state(phase) == engine.PHASE_PENDING:
        run.set_phase_state(phase, engine.PHASE_SUBMITTED, batch_id=batch_id)
    else:
        run.store.update_phase(run.run_id, phase, batch_id=batch_id)
    _set_run(run, engine.SUBMITTED)
    _update_entry(run, entry["label"], state=ENTRY_SUBMITTED, batch_id=batch_id)
    row = run.store.get_phase(run.run_id, phase)
    if row is not None and row["error"] == SUBMIT_NOT_CONFIRMED and not phase_entries(run, phase, *_UNRESOLVED):
        run.store.update_phase(run.run_id, phase, error="")


def _send(run: engine.Run, provider: Any, phase: str, entry: dict[str, Any], requests: Sequence[ModelRequest]) -> str:
    """Store the time, call ``submit_batch`` and store the answer. Return the batch identifier."""
    entry = _update_entry(run, entry["label"], state=ENTRY_SUBMITTING, submitted_after=time.time())
    try:
        batch_id = provider.submit_batch(list(requests), entry["label"])
    except AmbiguousSubmitError as exc:
        _update_entry(run, entry["label"], state=ENTRY_UNCONFIRMED)
        run.store.update_phase(run.run_id, phase, error=SUBMIT_NOT_CONFIRMED)
        raise SubmitNotConfirmedError(
            f"The submit of the phase {phase} of the run {run.run_id} is not confirmed ({exc}). "
            "The provider possibly has the batch. Run 'dream collect': the tool looks for the batch "
            "before it submits again."
        ) from exc
    except ProviderError:
        _update_entry(run, entry["label"], state=ENTRY_REJECTED)
        raise
    if not isinstance(batch_id, str) or not batch_id:
        raise DreamError("The provider gave no batch identifier. The tool stored no batch.")
    _confirm(run, phase, entry, batch_id)
    return batch_id


def submit_phase(
    run: engine.Run,
    provider: Any,
    phase: str,
    ctx: phases.PhaseContext,
    requests: Sequence[ModelRequest] | None = None,
) -> str | None:
    """Submit the requests of a phase as one batch. Return the batch identifier, or None.

    ``requests`` are the requests to submit. Without it the function submits the
    stored requests of the phase that were not sent. The requests are stored
    before this call. The function stores the deterministic label and the time
    first, then calls ``provider.submit_batch``, then stores the batch
    identifier. Raise ``SubmitNotConfirmedError`` when the result of the
    submit is not known.
    """
    if phase_entries(run, phase, *_UNRESOLVED):
        raise DreamError(
            f"A submit of the phase {phase} of the run {run.run_id} is not confirmed. "
            "Run 'dream collect' first."
        )
    requests = list(requests) if requests is not None else phases.pending_requests(run, phase)
    if not requests:
        return None
    _check_policy(run, ctx.provider)
    _check_request_limit(run, ctx.config)
    entries = load_ledger(run)
    number = 1 + sum(1 for e in entries if e["phase"] == phase)
    entry = {
        "label": batch_label(run.run_id, phase, number),
        "phase": phase,
        "request_ids": [request.request_id for request in requests],
        "state": ENTRY_SUBMITTING,
        "submitted_after": time.time(),
        "batch_id": "",
        "batch_state": "",
    }
    # The label and the time are stored before the call.
    _save_ledger(run, entries + [entry])
    return _send(run, provider, phase, entry, requests)


def _resolve(run: engine.Run, provider: Any, phase: str, ctx: phases.PhaseContext) -> int:
    """Find the batches of the submits that are not confirmed. Return the number of new submits."""
    submitted = 0
    for entry in phase_entries(run, phase, *_UNRESOLVED):
        lookup = provider.find_batch(entry["label"], float(entry["submitted_after"]), len(entry["request_ids"]))
        if lookup.outcome == "found":
            _confirm(run, phase, entry, lookup.batch_id)
        elif lookup.outcome == "none":
            # The provider has no such batch. Only now is a new submit safe.
            loaded = {request.request_id: request for request in phases.load_requests(run, phase)}
            requests = [loaded[rid] for rid in entry["request_ids"]]
            phases._check_budget(run, requests, ctx)
            _check_policy(run, ctx.provider)
            _send(run, provider, phase, entry, requests)
            submitted += 1
        else:
            raise UncertainBatchError(
                f"The tool cannot tell if the provider has the batch {entry['label']} of the run {run.run_id}. "
                "It submitted nothing. Look at the batches in the account of the provider. "
                f"If the batch is not there, cancel the run with 'dream cancel --run {run.run_id}' "
                "and start a new run."
            )
    return submitted


# ----- collect


def _collect_batch(run: engine.Run, provider: Any, phase: str, entry: dict[str, Any], ctx: phases.PhaseContext) -> str:
    """Read one open batch and accept its results. Return the batch state."""
    batch_id = entry["batch_id"]
    status = provider.batch_status(batch_id)
    results = provider.batch_results(batch_id)
    phases.accept_results(run, phase, results, ctx)
    if status.final:
        # A request with no result in a final batch did not run. It can be sent again.
        rows = {row["request_id"]: row for row in run.store.list_requests(run.run_id, phase)}
        missing = [
            ModelResult(rid, RESULT_EXPIRED, error="the batch ended without a result for this request")
            for rid in entry["request_ids"]
            if rows.get(rid) and rows[rid]["state"] == engine.REQUEST_SUBMITTED
        ]
        if missing:
            phases.accept_results(run, phase, missing, ctx)
        _update_entry(run, entry["label"], state=ENTRY_DONE, batch_state=status.state)
    else:
        _update_entry(run, entry["label"], batch_state=status.state)
    return status.state


def _stale_actions(
    run: engine.Run, root: str, validated: Sequence[dict[str, Any]], rejected: Sequence[dict[str, Any]] = ()
) -> list[str]:
    """Mark the actions whose target changed after the submit. Return their identifiers.

    The validation result decides if an action can be applied. This function
    only adds the mark ``stale`` and a warning. A rejected action has the
    identifier ``rejected-<index>``.
    """
    head = run.row()["head"]
    if not head or not root:
        return []
    try:
        done = subprocess.run(
            ["git", "diff", "--name-only", head, "--"],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            check=False,
        )
    except OSError:
        return []
    if done.returncode != 0:
        return []
    changed = {line.strip() for line in done.stdout.splitlines() if line.strip()}
    def hit(action: Any) -> bool:
        if not isinstance(action, dict):
            return False
        targets = {action.get("target"), action.get("new_target")}
        return bool(changed & {t for t in targets if isinstance(t, str) and t})

    stale = []
    for action in validated:
        if hit(action):
            action["stale"] = True
            action.setdefault("warnings", []).append("The target changed after the submit.")
            stale.append(str(action.get("action_id")))
    for entry in rejected:
        if hit(entry.get("action")):
            entry["stale"] = True
            stale.append(f"rejected-{entry.get('index')}")
    return stale


def _result(run: engine.Run, outcome: str, submitted: int, message: str = "", checked: Any = None, stale=()) -> BatchResult:
    estimated, actual = run_costs(run)
    return BatchResult(
        run_id=run.run_id,
        state=run.state,
        outcome=outcome,
        submitted=submitted,
        estimated=estimated,
        actual=actual,
        validated=tuple(checked.validated) if checked is not None else (),
        rejected=tuple(checked.rejected) if checked is not None else (),
        stale=tuple(stale),
        message=message,
    )


def _validate(run: engine.Run, identity: Any, config: Config, root: str) -> tuple[Any, list[str]]:
    checked = validation.validate_actions(run, phases.proposed_actions(run), None, identity, config)
    return checked, _stale_actions(run, root, checked.validated, checked.rejected)


def _advance(run: engine.Run, provider: Any, ctx: phases.PhaseContext, identity: Any, poll: bool) -> BatchResult:
    row = run.row()
    root = row["repo_root"] or ""
    state = run.state
    if state == engine.READY_FOR_REVIEW:
        checked, stale = _validate(run, identity, ctx.config, root)
        if not (run.directory / review.VALIDATION_FILE).is_file():
            review.store_validation(run, checked)
        return _result(run, OUTCOME_READY, 0, "The run is ready for review.", checked, stale)
    if state not in UNFINISHED_RUN_STATES:
        return _result(run, OUTCOME_FINISHED, 0, f"The run is in the final state '{state}'.")

    submitted = 0
    if state != engine.VALIDATING:
        for phase in run.phases():
            submitted += _resolve(run, provider, phase, ctx)
            if submitted:
                return _result(run, OUTCOME_SUBMITTED, submitted)
            open_entries = phase_entries(run, phase, ENTRY_SUBMITTED)
            if open_entries and not poll:
                return _result(run, OUTCOME_WAITING, submitted, "The provider did not give all results yet.")
            last_state = ""
            for entry in open_entries:
                last_state = _collect_batch(run, provider, phase, entry, ctx)
                if last_state == BATCH_CANCELLED:
                    _set_run(run, engine.CANCELLED)
                    return _result(
                        run, OUTCOME_CANCELLED, submitted, f"The batch of the phase {phase} was cancelled."
                    )
            if phase_entries(run, phase, ENTRY_SUBMITTED):
                return _result(run, OUTCOME_WAITING, submitted, "The provider did not give all results yet.")

            phase_state = run.phase_state(phase)
            if phase_state is None:
                # The upstream phase is parsed. Plan this phase now: the plan checks the cost ceiling.
                _PLANNERS[phase](run, ctx)
                phase_state = run.phase_state(phase)
            if phase_state == engine.PHASE_RESULTS_STORED:
                phases.accept_results(run, phase, [], ctx)
                phase_state = run.phase_state(phase)
            if phase_state == engine.PHASE_PARSED:
                continue
            if phase_state in (engine.PHASE_FAILED, engine.PHASE_EXPIRED):
                done = phase_entries(run, phase, ENTRY_DONE)
                expired = bool(done) and done[-1].get("batch_state") == BATCH_EXPIRED
                _set_run(run, engine.EXPIRED if expired else engine.FAILED)
                return _result(
                    run,
                    OUTCOME_EXPIRED if expired else OUTCOME_FAILED,
                    submitted,
                    f"No request of the phase {phase} gave a valid result. Start a new run.",
                )
            if phase_state == engine.PHASE_CANCELLED:
                _set_run(run, engine.CANCELLED)
                return _result(run, OUTCOME_CANCELLED, submitted, f"The phase {phase} is cancelled.")

            pending = phases.pending_requests(run, phase)
            if pending:
                phases.check_budget(run, phase, ctx)
                requests = pending
            else:
                # ``retry_set`` checks the cost ceiling for the retry.
                requests = phases.retry_set(run, phase, ctx)
                if requests and run.state == engine.SUBMITTED:
                    _set_run(run, engine.PARTIALLY_COMPLETED)
            if not requests:
                raise DreamError(
                    f"The phase {phase} of the run {run.run_id} is in the state '{phase_state}' "
                    "and has no request to submit. The run cannot continue."
                )
            submit_phase(run, provider, phase, ctx, requests)
            return _result(run, OUTCOME_SUBMITTED, submitted + 1)

        _set_run(run, engine.RUNNING)
        run.transition(engine.VALIDATING)
    checked, stale = _validate(run, identity, ctx.config, root)
    review.store_validation(run, checked)
    run.transition(engine.READY_FOR_REVIEW)
    return _result(run, OUTCOME_READY, submitted, "The run is ready for review.", checked, stale)


def advance(
    run: engine.Run,
    provider: Any,
    config: Config | None = None,
    *,
    identity: Any = None,
    table: pricing.PriceTable | None = None,
    lock_held: bool = False,
    poll: bool = True,
) -> BatchResult:
    """Move the run forward as far as the stored state and the provider permit.

    The function submits at most one batch, then returns. With ``poll`` false
    it does not read an open batch: ``dream submit`` uses this to return at once.
    It never calls ``provider.send``.
    """
    ctx = _ctx(run, provider, config, table)
    row = run.row()
    if identity is None:
        identity = row["repo_root"] or ""
    lock = nullcontext() if lock_held else locks.repo_lock(row["clone_id"])
    with lock:
        return _advance(run, provider, ctx, identity, poll)


def collect(
    run: engine.Run,
    provider: Any,
    config: Config | None = None,
    *,
    identity: Any = None,
    table: pricing.PriceTable | None = None,
    lock_held: bool = False,
) -> BatchResult:
    """Read the open batches of the run, accept the results and submit the next work.

    A second call for the same state changes nothing and submits nothing.
    """
    return advance(run, provider, config, identity=identity, table=table, lock_held=lock_held, poll=True)


# ----- cancel


@dataclass(frozen=True)
class CancelResult:
    """What ``cancel`` did. ``batches`` maps each batch identifier to its state after the cancel."""

    run_id: str
    state: str
    batches: dict[str, str]
    cancelled: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "state": self.state,
            "batches": dict(self.batches),
            "cancelled": self.cancelled,
            "note": CANCEL_NOTE,
        }

    def lines(self) -> list[str]:
        lines = [f"Run: {self.run_id}", f"State: {self.state}"]
        for batch_id, state in self.batches.items():
            lines.append(f"Batch {batch_id}: {state}")
        if self.cancelled:
            lines.append("The run is cancelled.")
        else:
            lines.append("The run is not cancelled: the provider finished the batch first. Run 'dream collect'.")
        lines.append(CANCEL_NOTE)
        return lines


CANCEL_NOTE = (
    "Cost that already accrued at the provider can remain. "
    "A cancel does not delete data at the provider."
)


def cancel(
    run: engine.Run,
    provider: Any,
    config: Config | None = None,
    *,
    table: pricing.PriceTable | None = None,
    lock_held: bool = False,
) -> CancelResult:
    """Ask the provider to cancel each open batch of the run, then read and report the real state."""
    ctx = _ctx(run, provider, config, table)
    row = run.row()
    lock = nullcontext() if lock_held else locks.repo_lock(row["clone_id"])
    with lock:
        state = run.state
        if state not in UNFINISHED_RUN_STATES:
            raise UsageError(f"The run {run.run_id} is in the state '{state}'. It cannot be cancelled.")
        batches: dict[str, str] = {}
        finished_first = False
        for phase in run.phases():
            for entry in phase_entries(run, phase, ENTRY_SUBMITTED):
                provider.cancel_batch(entry["batch_id"])
                # Report the real state, not the request of the cancel.
                batch_state = _collect_batch(run, provider, phase, entry, ctx)
                batches[entry["batch_id"]] = batch_state
                if batch_state not in (BATCH_CANCELLED, BATCH_EXPIRED):
                    finished_first = True
        cancelled = not finished_first or any(s == BATCH_CANCELLED for s in batches.values())
        if cancelled:
            _set_run(run, engine.CANCELLED)
        return CancelResult(run.run_id, run.state, batches, run.state == engine.CANCELLED)
