"""The immediate mode: run all phases of a run with standard requests.

``run_now`` sends the requests of each phase one at a time with
``provider.send``. It stores each result at once, so that each result is a
checkpoint. Then it goes to the next phase. After the last phase it calls
``validation.validate_actions`` and sets the run to ``ready_for_review``.

Rules of this module:

- It calls only ``provider.send``. It never calls a batch method.
- A request that has a stored result is not sent again. After a failure, a
  second call of ``run_now`` continues from the stored results.
- The cost ceiling is checked before each phase and before each retry. A
  ``BudgetError`` stops the run before the phase. The run stays as it is.
- It refuses a run of the batch mode. There is no path from the batch mode to
  a standard request.
- The model output is data. It never chooses a request, a path or a command.
"""
from __future__ import annotations

import dataclasses
from contextlib import nullcontext
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from dream import budget, engine, locks, phases, policy, pricing, review, validation
from dream.config import Config, load_config
from dream.errors import DreamError, UsageError
from dream.providers.base import RESULT_FAILED, ModelRequest, ModelResult, ProviderError

MODE_NOW = "now"

READY = "ready_for_review"
"""The run has proposals. The user can review them."""
NO_CHANGES_PROPOSED = "no_changes_proposed"
"""The model saw the input and proposed no change."""

_PLANNERS = {
    phases.EXTRACT: phases.plan_extract,
    phases.CONSOLIDATE: phases.plan_consolidate,
    phases.CRITIQUE: phases.plan_critique,
}
_OPEN_REQUEST_STATES = (engine.REQUEST_PENDING, engine.REQUEST_SUBMITTED)


class RequestLimitError(DreamError):
    """The run has more requests than ``limits.max_batch_requests`` permits."""


@dataclass(frozen=True)
class NowResult:
    """What ``run_now`` did.

    ``result`` is ``READY`` or ``NO_CHANGES_PROPOSED``. ``requests_sent`` is
    the number of standard requests of this call. ``estimated`` and ``actual``
    are the costs of the full run in US dollars. ``validated`` and
    ``rejected`` are the actions that ``validation.validate_actions`` gave.
    """

    run_id: str
    state: str
    result: str
    requests_sent: int
    estimated: float
    actual: float
    validated: tuple[dict[str, Any], ...] = ()
    rejected: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the result as JSON data. It has the counts of the actions, not their content."""
        return {
            "run_id": self.run_id,
            "state": self.state,
            "result": self.result,
            "requests_sent": self.requests_sent,
            "estimated_cost": self.estimated,
            "actual_cost": self.actual,
            "currency": budget.CEILING_CURRENCY,
            "validated": len(self.validated),
            "rejected": len(self.rejected),
        }

    def lines(self) -> list[str]:
        """The short result for the user."""
        lines = [
            f"Run: {self.run_id}",
            f"State: {self.state}",
            f"Estimated cost: {self.estimated:.4f} {budget.CEILING_CURRENCY}.",
            f"Actual cost from the token usage: {self.actual:.4f} {budget.CEILING_CURRENCY}. "
            "The invoice of the provider is the correct amount.",
            f"Requests sent in this call: {self.requests_sent}.",
        ]
        if self.result == NO_CHANGES_PROPOSED:
            lines.append("The model proposed no change.")
        else:
            lines.append(
                f"Actions: {len(self.validated)} passed the checks, {len(self.rejected)} did not pass. "
                "A human must review each action."
            )
        return lines


def run_costs(run: engine.Run) -> tuple[float, float]:
    """Return the estimated cost and the actual cost of the run, from the state store."""
    estimated = sum(row["estimated"] or 0.0 for row in run.store.list_costs(run.run_id))
    return estimated, budget.spent(run.store, run.run_id)


def _config_for(run: engine.Run, name: str, config: Config | None) -> Config:
    """Return the configuration to use. Without a model, take the models of the manifest."""
    config = config if config is not None else load_config()
    models = config.models
    if models.extraction and models.consolidation:
        return config
    stored = run.manifest().get("models") or {}
    return dataclasses.replace(
        config,
        models=dataclasses.replace(
            models,
            provider=models.provider or name,
            extraction=models.extraction or str(stored.get("extraction") or ""),
            consolidation=models.consolidation or str(stored.get("consolidation") or ""),
        ),
    )


def _check_request_limit(run: engine.Run, config: Config) -> None:
    limit = config.limits.max_batch_requests
    count = len(run.store.list_requests(run.run_id))
    if count > limit:
        raise RequestLimitError(
            f"The run {run.run_id} has {count} requests. This is more than limits.max_batch_requests ({limit}). "
            "The tool stopped and sent no request of this phase. Increase the limit in the user configuration "
            "and run the command again, or cancel the run."
        )


def _open_requests(run: engine.Run, phase: str) -> list[ModelRequest]:
    """Return the requests of the phase that have no result, in plan order."""
    rows = {row["request_id"]: row for row in run.store.list_requests(run.run_id, phase)}
    return [
        request
        for request in phases.load_requests(run, phase)
        if rows[request.request_id]["state"] in _OPEN_REQUEST_STATES
    ]


def _send_one(run: engine.Run, phase: str, request: ModelRequest, provider: Any, ctx: phases.PhaseContext) -> None:
    """Send one standard request and store its result at once."""
    row = run.store.get_request(run.run_id, request.request_id)
    if row is not None and row["state"] == engine.REQUEST_SUBMITTED:
        # A process stopped after it sent the request. No result is stored, thus send it again.
        run.store.update_request(run.run_id, request.request_id, attempts=row["attempts"] + 1)
    else:
        phases.mark_sent(run, phase, [request.request_id])
    try:
        result = provider.send(request)
    except ProviderError as exc:
        if not exc.retryable:
            # The request stays open. A later call sends it again.
            raise
        result = ModelResult(request.request_id, RESULT_FAILED, error=str(exc), retryable=True)
    if not isinstance(result, ModelResult) or result.request_id != request.request_id:
        raise DreamError(
            f"The provider gave a result that does not agree with the request {request.request_id}. "
            "The tool did not store it."
        )
    phases.accept_results(run, phase, [result], ctx)


def _fail(run: engine.Run, phase: str) -> DreamError:
    if run.state in engine.ACTIVE_RUN_STATES:
        run.transition(engine.FAILED)
    return DreamError(
        f"The run {run.run_id} failed: no request of the phase {phase} gave a valid result. "
        "Start a new run with the same command."
    )


def _run_phase(run: engine.Run, phase: str, provider: Any, ctx: phases.PhaseContext) -> int:
    """Do one phase. Return the number of requests that this call sent."""
    state = run.phase_state(phase)
    if state == engine.PHASE_PARSED:
        return 0
    if state in (engine.PHASE_FAILED, engine.PHASE_EXPIRED):
        raise _fail(run, phase)
    if state == engine.PHASE_CANCELLED:
        raise DreamError(f"The phase {phase} of the run {run.run_id} is cancelled. The run cannot continue.")
    if state is None or (state == engine.PHASE_PENDING and not run.has_artifact(engine.requests_name(phase))):
        # The plan checks the cost ceiling before it stores a request.
        _PLANNERS[phase](run, ctx)
    _check_request_limit(run, ctx.config)

    sent = 0
    while True:
        waiting = _open_requests(run, phase)
        if waiting:
            phases.check_budget(run, phase, ctx)
        else:
            # ``retry_set`` checks the cost ceiling for the retry.
            waiting = phases.retry_set(run, phase, ctx)
        if not waiting:
            break
        if run.state == engine.PREPARED:
            run.transition(engine.RUNNING)
        for request in waiting:
            _send_one(run, phase, request, provider, ctx)
            sent += 1

    if run.phase_state(phase) == engine.PHASE_RESULTS_STORED:
        # A process stopped after the last result. Finish the phase now.
        phases.accept_results(run, phase, [], ctx)
    state = run.phase_state(phase)
    if state == engine.PHASE_FAILED:
        raise _fail(run, phase)
    if state != engine.PHASE_PARSED:
        raise DreamError(
            f"The phase {phase} of the run {run.run_id} is in the state {state!r} and cannot continue."
        )
    return sent


def _validate(run: engine.Run, identity: Any, config: Config) -> validation.ValidationResult:
    return validation.validate_actions(run, phases.proposed_actions(run), None, identity, config)


def _result(run: engine.Run, sent: int, checked: validation.ValidationResult) -> NowResult:
    estimated, actual = run_costs(run)
    return NowResult(
        run_id=run.run_id,
        state=run.state,
        result=READY if (checked.validated or checked.rejected) else NO_CHANGES_PROPOSED,
        requests_sent=sent,
        estimated=estimated,
        actual=actual,
        validated=tuple(checked.validated),
        rejected=tuple(checked.rejected),
    )


def run_now(
    run: engine.Run,
    provider: Any,
    config: Config | None = None,
    *,
    identity: Any = None,
    table: pricing.PriceTable | None = None,
    lock_held: bool = False,
) -> NowResult:
    """Run all phases of ``run`` with standard requests, then validate the actions.

    ``provider`` is the provider of the run. ``config`` is the configuration:
    without it the function loads the user configuration. ``identity`` is the
    ``RepoIdentity`` of the repository: without it the function uses the
    repository root of the run. ``table`` is the price table.

    The function can be called again after a failure. It then continues from
    the stored results. Raise ``NotAuthorizedError`` when the user did not
    permit the submission, ``BudgetError`` when the cost ceiling stops a
    phase, ``RequestLimitError`` when the run has too many requests, and
    ``LockedError`` when another process works on the repository.
    """
    row = run.row()
    name = getattr(provider, "name", None)
    if not isinstance(name, str) or not name:
        raise UsageError("The provider has no name. The tool cannot check the authorization or the price.")
    if row["mode"] != MODE_NOW:
        raise UsageError(
            f"The run {run.run_id} has the mode '{row['mode']}'. The immediate mode does not continue it. "
            "The tool never changes a run from the batch mode to standard requests."
        )
    if row["provider"] and row["provider"] != name:
        raise UsageError(
            f"The run {run.run_id} is a run of the provider '{row['provider']}'. "
            f"The tool does not continue it with the provider '{name}'."
        )
    config = _config_for(run, name, config)
    root = row["repo_root"] or ""
    if identity is None:
        identity = root
    ctx = phases.PhaseContext(config, name, pricing.MODE_STANDARD, table)

    lock = nullcontext() if lock_held else locks.repo_lock(row["clone_id"])
    with lock:
        state = run.state
        if state == engine.READY_FOR_REVIEW:
            checked = _validate(run, identity, config)
            if not (run.directory / review.VALIDATION_FILE).is_file():
                review.store_validation(run, checked)
            return _result(run, 0, checked)
        if state not in engine.ACTIVE_RUN_STATES and state != engine.VALIDATING:
            raise DreamError(f"The run {run.run_id} is in the state '{state}'. The tool cannot continue it.")
        # No data leaves the machine until the user permits the clone and the provider.
        policy.check(SimpleNamespace(clone_id=row["clone_id"], root=root), name)

        sent = 0
        if state != engine.VALIDATING:
            for phase in run.phases():
                sent += _run_phase(run, phase, provider, ctx)
            if run.state == engine.PREPARED:
                run.transition(engine.RUNNING)
            run.transition(engine.VALIDATING)
        checked = _validate(run, identity, config)
        review.store_validation(run, checked)
        run.transition(engine.READY_FOR_REVIEW)
        return _result(run, sent, checked)
