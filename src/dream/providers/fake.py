"""A fake provider for tests and for the demonstration. It makes no network call.

The fake keeps all batches in memory. Set its attributes to get a special behavior:

- `reverse_results`: `batch_results` returns the results in the opposite order.
- `unfinished`: request identifiers that get no result. `hold_all` holds all requests.
  Call `finish()` to release them.
- `expire`: a batch that is not final becomes `expired` at the next status or results call.
- `ambiguous_submit`: the next submit stores the batch and then raises
  `AmbiguousSubmitError`. Set `store_on_ambiguous` to False to lose the batch as well.
- `fail_requests`: request identifiers that get a `failed` result.
- `supports_label`: False makes `find_batch` use the submit time and the request count.

`calls` counts the calls of each method.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

from dream.errors import UsageError
from dream.providers.base import (
    BATCH_CANCELLED,
    BATCH_COMPLETED,
    BATCH_EXPIRED,
    BATCH_RUNNING,
    RESULT_CANCELLED,
    RESULT_EXPIRED,
    RESULT_FAILED,
    RESULT_SUCCEEDED,
    AmbiguousSubmitError,
    BatchLookup,
    BatchStatus,
    Capabilities,
    ModelRequest,
    ModelResult,
    Provider,
    ProviderError,
)

STANDARD_METHODS = ("send",)
BATCH_METHODS = ("submit_batch", "find_batch", "batch_status", "batch_results", "cancel_batch")
COUNTED_METHODS = ("capabilities",) + STANDARD_METHODS + BATCH_METHODS


@dataclass
class _Batch:
    batch_id: str
    label: str
    created_at: float
    requests: list[ModelRequest]
    # The final state when the batch was cancelled or expired. Empty before that.
    ended: str = ""
    # The requests that had no result when the batch ended.
    dropped: set[str] = field(default_factory=set)


def _estimate_tokens(text: str) -> int:
    return (len(text) + 3) // 4


class FakeProvider(Provider):
    """A provider that answers from a function. `responder` maps a request to a result text."""

    def __init__(
        self,
        responder: Callable[[ModelRequest], str],
        name: str = "fake",
        clock: Callable[[], float] = time.time,
        unknown_models: Iterable[str] = (),
    ):
        self.name = name
        self._responder = responder
        self._clock = clock
        self._unknown_models = set(unknown_models)
        self._batches: dict[str, _Batch] = {}
        self.calls: dict[str, int] = {method: 0 for method in COUNTED_METHODS}
        self.reverse_results = False
        self.unfinished: set[str] = set()
        self.hold_all = False
        self.expire = False
        self.ambiguous_submit = False
        self.store_on_ambiguous = True
        self.fail_requests: set[str] = set()
        self.supports_label = True

    # Helpers for tests.

    @property
    def standard_calls(self) -> int:
        """The number of standard requests."""
        return sum(self.calls[method] for method in STANDARD_METHODS)

    @property
    def batch_calls(self) -> int:
        """The number of calls of all batch methods."""
        return sum(self.calls[method] for method in BATCH_METHODS)

    @property
    def batch_ids(self) -> list[str]:
        """The identifiers of the stored batches, in the order of the submits."""
        return list(self._batches)

    def finish(self, *request_ids: str) -> None:
        """Release held requests. With no argument, release all of them."""
        if request_ids:
            self.unfinished.difference_update(request_ids)
        else:
            self.unfinished.clear()
            self.hold_all = False

    # The provider interface.

    def capabilities(self, model: str) -> Capabilities:
        self.calls["capabilities"] += 1
        if model in self._unknown_models:
            raise UsageError("the provider %s does not know the model %s" % (self.name, model))
        return Capabilities(batch=True, structured_output=True)

    def send(self, request: ModelRequest) -> ModelResult:
        self.calls["send"] += 1
        return self._answer(request)

    def submit_batch(self, requests: Sequence[ModelRequest], label: str) -> str:
        self.calls["submit_batch"] += 1
        requests = list(requests)
        if not requests:
            raise ProviderError("a batch must have one request or more")
        ids = [request.request_id for request in requests]
        if len(set(ids)) != len(ids):
            raise ProviderError("a batch must not have the same request_id two times")
        batch_id = "fake-batch-%d" % (self.calls["submit_batch"],)
        batch = _Batch(batch_id, label, self._clock(), requests)
        if self.ambiguous_submit:
            self.ambiguous_submit = False
            if self.store_on_ambiguous:
                self._batches[batch_id] = batch
            raise AmbiguousSubmitError("the submit was sent and the result is not known")
        self._batches[batch_id] = batch
        return batch_id

    def find_batch(self, label: str, submitted_after: float, request_count: int) -> BatchLookup:
        self.calls["find_batch"] += 1
        if self.supports_label:
            matches = [b for b in self._batches.values() if b.label == label]
        else:
            matches = [
                b
                for b in self._batches.values()
                if b.created_at >= submitted_after and len(b.requests) == request_count
            ]
        if not matches:
            return BatchLookup.none()
        if len(matches) > 1:
            return BatchLookup.uncertain()
        return BatchLookup.found(matches[0].batch_id)

    def batch_status(self, batch_id: str) -> BatchStatus:
        self.calls["batch_status"] += 1
        return self._status(self._get(batch_id))

    def batch_results(self, batch_id: str) -> list[ModelResult]:
        self.calls["batch_results"] += 1
        results = self._results(self._get(batch_id))
        if self.reverse_results:
            results.reverse()
        return results

    def cancel_batch(self, batch_id: str) -> BatchStatus:
        self.calls["cancel_batch"] += 1
        batch = self._get(batch_id)
        self._apply_expiry(batch)
        pending = self._pending(batch)
        if not batch.ended and pending:
            batch.ended = BATCH_CANCELLED
            batch.dropped = pending
        return self._status(batch)

    # Internal.

    def _get(self, batch_id: str) -> _Batch:
        batch = self._batches.get(batch_id)
        if batch is None:
            raise ProviderError("the batch %s does not exist" % (batch_id,))
        return batch

    def _pending(self, batch: _Batch) -> set[str]:
        if batch.ended:
            return set()
        ids = {request.request_id for request in batch.requests}
        return ids if self.hold_all else ids & self.unfinished

    def _apply_expiry(self, batch: _Batch) -> None:
        if self.expire and not batch.ended:
            batch.dropped = self._pending(batch)
            batch.ended = BATCH_EXPIRED

    def _answer(self, request: ModelRequest) -> ModelResult:
        input_tokens = _estimate_tokens(request.system) + _estimate_tokens(request.user)
        if request.request_id in self.fail_requests:
            return ModelResult(
                request.request_id,
                RESULT_FAILED,
                input_tokens=input_tokens,
                error="the fake provider failed this request",
            )
        try:
            text = self._responder(request)
        except ProviderError as exc:
            return ModelResult(
                request.request_id, RESULT_FAILED, error=str(exc), retryable=exc.retryable
            )
        return ModelResult(
            request.request_id,
            RESULT_SUCCEEDED,
            text=text,
            input_tokens=input_tokens,
            output_tokens=_estimate_tokens(text),
        )

    def _results(self, batch: _Batch) -> list[ModelResult]:
        self._apply_expiry(batch)
        pending = self._pending(batch)
        dropped_status = RESULT_EXPIRED if batch.ended == BATCH_EXPIRED else RESULT_CANCELLED
        results = []
        for request in batch.requests:
            if request.request_id in pending:
                continue
            if request.request_id in batch.dropped:
                results.append(ModelResult(request.request_id, dropped_status))
            else:
                results.append(self._answer(request))
        return results

    def _status(self, batch: _Batch) -> BatchStatus:
        results = self._results(batch)
        pending = len(batch.requests) - len(results)
        if batch.ended:
            state = batch.ended
        elif pending:
            state = BATCH_RUNNING
        else:
            state = BATCH_COMPLETED

        def count(status: str) -> int:
            return sum(1 for result in results if result.status == status)

        return BatchStatus(
            batch_id=batch.batch_id,
            state=state,
            total=len(batch.requests),
            pending=pending,
            succeeded=count(RESULT_SUCCEEDED),
            failed=count(RESULT_FAILED),
            expired=count(RESULT_EXPIRED),
            cancelled=count(RESULT_CANCELLED),
        )
