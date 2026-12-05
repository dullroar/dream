"""The provider interface: requests, results, batch status, errors and the abstract class.

A provider sends prepared requests to one model API. The same `ModelRequest` goes to
the standard API (`send`) or to the Batch API (`submit_batch`). The model output is data.
"""
from __future__ import annotations

import abc
import re
from dataclasses import dataclass
from typing import Any, Sequence

from dream.errors import DreamError

# Status values of one result.
RESULT_SUCCEEDED = "succeeded"
RESULT_FAILED = "failed"
RESULT_EXPIRED = "expired"
RESULT_CANCELLED = "cancelled"
RESULT_STATUSES = (RESULT_SUCCEEDED, RESULT_FAILED, RESULT_EXPIRED, RESULT_CANCELLED)

# State values of one batch.
BATCH_SUBMITTED = "submitted"
BATCH_RUNNING = "running"
BATCH_COMPLETED = "completed"
BATCH_FAILED = "failed"
BATCH_EXPIRED = "expired"
BATCH_CANCELLED = "cancelled"
BATCH_STATES = (
    BATCH_SUBMITTED,
    BATCH_RUNNING,
    BATCH_COMPLETED,
    BATCH_FAILED,
    BATCH_EXPIRED,
    BATCH_CANCELLED,
)
# A batch in one of these states does not change again.
BATCH_FINAL_STATES = (BATCH_COMPLETED, BATCH_FAILED, BATCH_EXPIRED, BATCH_CANCELLED)

# Answers of `find_batch`.
LOOKUP_FOUND = "found"
LOOKUP_NONE = "none"
LOOKUP_UNCERTAIN = "uncertain"
LOOKUP_OUTCOMES = (LOOKUP_FOUND, LOOKUP_NONE, LOOKUP_UNCERTAIN)

# Both providers accept a request identifier of this form.
REQUEST_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


class ProviderError(DreamError):
    """A failure of a provider call. `retryable` tells if the same call can succeed later."""

    def __init__(self, message: str, retryable: bool = False, exit_code: int | None = None):
        super().__init__(message, exit_code)
        self.retryable = retryable


class AmbiguousSubmitError(ProviderError):
    """The request was sent and the result is not known.

    The provider possibly stored the batch. Do not submit again before `find_batch`
    gives an answer.
    """

    def __init__(self, message: str, exit_code: int | None = None):
        super().__init__(message, retryable=False, exit_code=exit_code)


@dataclass(frozen=True)
class ModelRequest:
    """One prepared request. It is the same for the standard API and the Batch API."""

    request_id: str
    model: str
    system: str
    user: str
    schema: dict[str, Any] | None
    max_output_tokens: int

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not REQUEST_ID_PATTERN.match(self.request_id):
            raise ValueError("request_id must match " + REQUEST_ID_PATTERN.pattern)
        if not isinstance(self.max_output_tokens, int) or self.max_output_tokens < 1:
            raise ValueError("max_output_tokens must be a positive integer")


@dataclass(frozen=True)
class ModelResult:
    """The result of one request. `text` is model output: handle it as data."""

    request_id: str
    status: str
    text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    error: str = ""
    retryable: bool = False

    def __post_init__(self) -> None:
        if self.status not in RESULT_STATUSES:
            raise ValueError("unknown result status: %r" % (self.status,))

    @property
    def ok(self) -> bool:
        return self.status == RESULT_SUCCEEDED


@dataclass(frozen=True)
class BatchStatus:
    """The state of one batch and the count of requests in each condition."""

    batch_id: str
    state: str
    total: int = 0
    pending: int = 0
    succeeded: int = 0
    failed: int = 0
    expired: int = 0
    cancelled: int = 0

    def __post_init__(self) -> None:
        if self.state not in BATCH_STATES:
            raise ValueError("unknown batch state: %r" % (self.state,))

    @property
    def final(self) -> bool:
        """True when the batch does not change again."""
        return self.state in BATCH_FINAL_STATES


@dataclass(frozen=True)
class Capabilities:
    """What one model of a provider can do."""

    batch: bool
    structured_output: bool


@dataclass(frozen=True)
class BatchLookup:
    """The answer of `find_batch`.

    - `found`: `batch_id` is the batch of the unclear submit.
    - `none`: the provider has no such batch. A new submit is safe.
    - `uncertain`: the provider cannot tell. The tool must stop and ask the user.
    """

    outcome: str
    batch_id: str = ""

    def __post_init__(self) -> None:
        if self.outcome not in LOOKUP_OUTCOMES:
            raise ValueError("unknown lookup outcome: %r" % (self.outcome,))
        if (self.outcome == LOOKUP_FOUND) != bool(self.batch_id):
            raise ValueError("batch_id is necessary for 'found' and only for 'found'")

    @classmethod
    def found(cls, batch_id: str) -> "BatchLookup":
        return cls(LOOKUP_FOUND, batch_id)

    @classmethod
    def none(cls) -> "BatchLookup":
        return cls(LOOKUP_NONE)

    @classmethod
    def uncertain(cls) -> "BatchLookup":
        return cls(LOOKUP_UNCERTAIN)


class Provider(abc.ABC):
    """The interface of a model provider.

    A provider class takes its transport as a constructor argument, so that a test
    injects a fake transport. A provider does not retry a batch submit by itself.
    """

    #: The name of the provider in the configuration, for example "fake".
    name: str = ""

    @abc.abstractmethod
    def capabilities(self, model: str) -> Capabilities:
        """Return what `model` can do. An unknown model raises `UsageError`."""

    @abc.abstractmethod
    def send(self, request: ModelRequest) -> ModelResult:
        """Send one standard request and return its result.

        A failure of the call raises `ProviderError`. A failure of the request can also
        come back as a result with the status `failed`.
        """

    @abc.abstractmethod
    def submit_batch(self, requests: Sequence[ModelRequest], label: str) -> str:
        """Submit the requests as one batch and return the batch identifier.

        `label` is deterministic: the same run and phase give the same label. If the
        request was sent and the result is not known, raise `AmbiguousSubmitError`.
        """

    @abc.abstractmethod
    def find_batch(self, label: str, submitted_after: float, request_count: int) -> BatchLookup:
        """Find the batch of an unclear submit.

        A provider that can store a label on a batch finds the batch by `label`.
        A provider that cannot uses `submitted_after` (seconds since the epoch, UTC)
        and `request_count`.
        """

    @abc.abstractmethod
    def batch_status(self, batch_id: str) -> BatchStatus:
        """Return the state of the batch."""

    @abc.abstractmethod
    def batch_results(self, batch_id: str) -> list[ModelResult]:
        """Return the results that are available, in any order.

        Match each result to its request by `request_id`, never by position. A request
        with no final result is not in the list.
        """

    @abc.abstractmethod
    def cancel_batch(self, batch_id: str) -> BatchStatus:
        """Ask the provider to cancel the batch and return the new state."""
