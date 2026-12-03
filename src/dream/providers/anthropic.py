"""The Anthropic provider. It calls the official REST API through the injected transport.

All API facts in this module come from the section "Anthropic" and the part "Anthropic
reference details" of `docs/research/providers.md`. The module does not import a vendor SDK and does not log.
The API key goes only into the request header. It never goes into an error message.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Mapping, Sequence
from urllib.parse import urlencode

from dream.errors import UsageError
from dream.providers.base import (
    BATCH_CANCELLED,
    BATCH_COMPLETED,
    BATCH_EXPIRED,
    BATCH_FAILED,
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
from dream.providers.http import HttpResponse, HttpTransport, TransportError

API_BASE = "https://api.anthropic.com"
API_VERSION = "2026-10-21"
KEY_VARIABLE = "ANTHROPIC_API_KEY"

MESSAGES_PATH = "/v1/messages"
BATCHES_PATH = "/v1/messages/batches"

# The limits of one batch.
MAX_BATCH_REQUESTS = 100_000
MAX_BATCH_BYTES = 256 * 1024 * 1024

# The models of the record. All of them support batch and structured output.
MODEL_CAPABILITIES: dict[str, Capabilities] = {
    "claude-haiku-5-5": Capabilities(batch=True, structured_output=True),
    "claude-sonnet-5-5": Capabilities(batch=True, structured_output=True),
    "claude-opus-5-5": Capabilities(batch=True, structured_output=True),
}

# Without the header `x-should-retry`, these statuses are safe to retry.
# Each status of 500 or more is also safe to retry.
RETRYABLE_STATUSES = frozenset({408, 409, 429})

# The error types of the retryable statuses 409, 500, 504 and 529. A result item of a
# batch has an error type and no HTTP status. `rate_limit_error` is not in the set: an
# item has no `retry-after` header, and a 429 without that header must not be retried.
RETRYABLE_ERROR_TYPES = frozenset({"conflict_error", "api_error", "timeout_error", "overloaded_error"})

# With these stop reasons the output can fail the schema.
BAD_STOP_REASONS = frozenset({"max_tokens", "refusal"})

# The batch list. `limit` can be 1 to 1000. The newest batch is first, so the search
# usually ends on the first page. The page limit stops a search that does not end.
LIST_PAGE_LIMIT = 100
MAX_LIST_PAGES = 20

_COUNT_NAMES = ("processing", "succeeded", "errored", "canceled", "expired")
_BATCH_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_REDACTED = "<redacted>"
_MAX_MESSAGE_CHARS = 300


class AnthropicProvider(Provider):
    """The provider for the Anthropic Messages API and the Message Batches API.

    `environ` is the mapping that holds the key variable. The default is `os.environ`.
    The provider reads the key at each call and does not keep it.
    """

    name = "anthropic"

    def __init__(
        self,
        transport: HttpTransport,
        environ: Mapping[str, str] | None = None,
        timeout: float = 60.0,
    ):
        self._transport = transport
        self._environ = environ if environ is not None else os.environ
        self._timeout = timeout

    # The provider interface.

    def capabilities(self, model: str) -> Capabilities:
        found = MODEL_CAPABILITIES.get(model)
        if found is None:
            raise UsageError("the provider %s does not know the model %s" % (self.name, model))
        return found

    def send(self, request: ModelRequest) -> ModelResult:
        self.capabilities(request.model)
        response = self._call("POST", MESSAGES_PATH, _message_body(request))
        if response.status != 200:
            raise self._http_error("the standard request", response)
        message = self._json(response, "the standard request")
        return _message_result(request.request_id, message)

    def submit_batch(self, requests: Sequence[ModelRequest], label: str) -> str:
        # The API has no label field on a batch. `label` is not sent.
        requests = list(requests)
        if not requests:
            raise ProviderError("a batch must have one request or more")
        if len(requests) > MAX_BATCH_REQUESTS:
            raise ProviderError("a batch must not have more than %d requests" % (MAX_BATCH_REQUESTS,))
        ids = [request.request_id for request in requests]
        if len(set(ids)) != len(ids):
            raise ProviderError("a batch must not have the same request_id two times")
        for request in requests:
            self.capabilities(request.model)
        body = {
            "requests": [
                {"custom_id": request.request_id, "params": _message_body(request)}
                for request in requests
            ]
        }
        data = _encode(body)
        if len(data) > MAX_BATCH_BYTES:
            raise ProviderError("the batch is larger than %d bytes" % (MAX_BATCH_BYTES,))
        headers = self._headers()
        try:
            response = self._transport.request(
                "POST", API_BASE + BATCHES_PATH, headers=headers, body=data, timeout=self._timeout
            )
        except TransportError as exc:
            raise AmbiguousSubmitError(
                "the batch submit got no response and the result is not known: %s"
                % (self._scrub(str(exc)),)
            ) from None
        if response.status >= 500 or response.status == 408:
            # A timeout or a server failure. The server possibly stored the batch.
            raise AmbiguousSubmitError(
                "the batch submit got the HTTP status %d and the result is not known"
                % (response.status,)
            )
        if response.status != 200:
            raise self._http_error("the batch submit", response)
        try:
            batch_id = self._json(response, "the batch submit").get("id")
        except ProviderError:
            batch_id = None
        if not isinstance(batch_id, str) or not batch_id:
            raise AmbiguousSubmitError(
                "the batch submit got an answer without a batch identifier and the result is not known"
            )
        return batch_id

    def find_batch(self, label: str, submitted_after: float, request_count: int) -> BatchLookup:
        """Find the batch of an unclear submit from the list of the batches.

        The API has no label on a batch, so `label` is not used. The list has the newest
        batch first. A candidate is a batch whose `created_at` is at or after
        `submitted_after`. No candidate gives `none`. One candidate whose total of
        `request_counts` equals `request_count` gives `found`. Each other case gives
        `uncertain`, also a list that the method cannot read fully. The provider does not
        know the state store: the caller must check that the found batch is not known.
        """
        candidates: list[dict[str, Any]] = []
        after_id = ""
        for _ in range(MAX_LIST_PAGES):
            query = {"limit": str(LIST_PAGE_LIMIT)}
            if after_id:
                query["after_id"] = after_id
            response = self._call("GET", BATCHES_PATH + "?" + urlencode(query))
            if response.status != 200:
                raise self._http_error("the batch list request", response)
            page = self._json(response, "the batch list request")
            batches = page.get("data")
            if not isinstance(batches, list):
                return BatchLookup.uncertain()
            for batch in batches:
                created_at = _timestamp(batch.get("created_at")) if isinstance(batch, dict) else None
                if created_at is None:
                    return BatchLookup.uncertain()
                if created_at < submitted_after:
                    # All batches after this one in the list are older.
                    return _lookup(candidates, request_count)
                candidates.append(batch)
            has_more = page.get("has_more")
            if has_more is False:
                return _lookup(candidates, request_count)
            after_id = page.get("last_id")
            if has_more is not True or not isinstance(after_id, str) or not after_id:
                return BatchLookup.uncertain()
        # Too many pages. The method did not see the full list.
        return BatchLookup.uncertain()

    def batch_status(self, batch_id: str) -> BatchStatus:
        response = self._call("GET", _batch_path(batch_id))
        if response.status != 200:
            raise self._http_error("the batch status request", response)
        return _batch_status(batch_id, self._json(response, "the batch status request"))

    def batch_results(self, batch_id: str) -> list[ModelResult]:
        response = self._call("GET", _batch_path(batch_id) + "/results")
        if response.status != 200:
            raise self._http_error("the batch results request", response)
        try:
            text = response.body.decode("utf-8")
        except UnicodeDecodeError:
            raise ProviderError("the batch results are not UTF-8 text") from None
        results: list[ModelResult] = []
        seen: set[str] = set()
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                raise ProviderError("line %d of the batch results is not JSON" % (number,)) from None
            result = _item_result(item, number)
            if result.request_id in seen:
                raise ProviderError(
                    "the batch results have the request %s two times" % (result.request_id,)
                )
            seen.add(result.request_id)
            results.append(result)
        return results

    def cancel_batch(self, batch_id: str) -> BatchStatus:
        # The response is the batch object. Its status is not always `canceling`.
        response = self._call("POST", _batch_path(batch_id) + "/cancel")
        if response.status != 200:
            raise self._http_error("the batch cancel request", response)
        return _batch_status(batch_id, self._json(response, "the batch cancel request"))

    # Internal.

    def _key(self) -> str:
        key = self._environ.get(KEY_VARIABLE, "")
        if not isinstance(key, str) or not key.strip():
            raise UsageError(
                "the environment variable %s is not set. It must hold the API key." % (KEY_VARIABLE,)
            )
        return key.strip()

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._key(),
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        }

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> HttpResponse:
        headers = self._headers()
        data = _encode(body) if body is not None else None
        try:
            return self._transport.request(
                method, API_BASE + path, headers=headers, body=data, timeout=self._timeout
            )
        except TransportError as exc:
            raise TransportError(self._scrub(str(exc))) from None

    def _scrub(self, text: str) -> str:
        """Remove the key from text that goes into an error message."""
        key = self._environ.get(KEY_VARIABLE, "")
        if isinstance(key, str) and key.strip():
            text = text.replace(key, _REDACTED).replace(key.strip(), _REDACTED)
        return text

    def _json(self, response: HttpResponse, what: str) -> dict[str, Any]:
        try:
            data = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ProviderError("%s got an answer that is not JSON" % (what,)) from None
        if not isinstance(data, dict):
            raise ProviderError("%s got an answer that is not a JSON object" % (what,))
        return data

    def _http_error(self, what: str, response: HttpResponse) -> ProviderError:
        kind, message = "", ""
        try:
            kind, message = _error_parts(json.loads(response.body.decode("utf-8")))
        except (UnicodeDecodeError, ValueError):
            pass
        text = "%s failed with the HTTP status %d" % (what, response.status)
        if kind:
            text += " (%s)" % (kind,)
        if message:
            text += ": " + message
        request_id = response.headers.get("request-id", "")
        if request_id:
            text += " [request-id %s]" % (request_id,)
        return ProviderError(self._scrub(text), retryable=_is_retryable(response))


def _encode(body: dict[str, Any]) -> bytes:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _batch_path(batch_id: str) -> str:
    if not isinstance(batch_id, str) or not _BATCH_ID_PATTERN.match(batch_id):
        raise ProviderError("the batch identifier is not valid")
    return "%s/%s" % (BATCHES_PATH, batch_id)


def _timestamp(value: Any) -> float | None:
    """Change an RFC 3339 text with a time zone to seconds since the epoch. None if not valid."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.timestamp()


def _lookup(candidates: list[dict[str, Any]], request_count: int) -> BatchLookup:
    """Give the answer of `find_batch` for the batches at or after the submit time."""
    if not candidates:
        return BatchLookup.none()
    if len(candidates) > 1:
        return BatchLookup.uncertain()
    batch = candidates[0]
    batch_id = batch.get("id")
    counts = batch.get("request_counts")
    if not isinstance(batch_id, str) or not _BATCH_ID_PATTERN.match(batch_id):
        return BatchLookup.uncertain()
    if not isinstance(counts, dict):
        return BatchLookup.uncertain()
    total = sum(_count(counts.get(name)) for name in _COUNT_NAMES)
    if total != request_count:
        return BatchLookup.uncertain()
    return BatchLookup.found(batch_id)


def _message_body(request: ModelRequest) -> dict[str, Any]:
    """Build the body of one Messages request. It is the same for both modes."""
    body: dict[str, Any] = {
        "model": request.model,
        "max_tokens": request.max_output_tokens,
        "messages": [{"role": "user", "content": request.user}],
    }
    if request.system:
        body["system"] = request.system
    if request.schema is not None:
        body["output_config"] = {"format": {"type": "json_schema", "schema": request.schema}}
    return body


def _is_retryable(response: HttpResponse) -> bool:
    """Tell if the same call can succeed later, from the status and the headers."""
    advice = response.headers.get("x-should-retry", "").strip().lower()
    if advice == "true":
        return True
    if advice == "false":
        return False
    if response.status == 429:
        # A 429 without `retry-after` is the spend cap. It does not clear by itself.
        return bool(response.headers.get("retry-after", "").strip())
    return response.status in RETRYABLE_STATUSES or response.status >= 500


def _error_parts(data: Any) -> tuple[str, str]:
    """Return the type and the message of an error body, or of its inner error object."""
    if not isinstance(data, dict):
        return "", ""
    inner = data.get("error")
    if isinstance(inner, dict):
        data = inner
    kind = data.get("type")
    message = data.get("message")
    kind = kind if isinstance(kind, str) else ""
    message = message if isinstance(message, str) else ""
    return kind[:_MAX_MESSAGE_CHARS], message[:_MAX_MESSAGE_CHARS]


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _message_result(request_id: str, message: Any) -> ModelResult:
    """Map one Messages response to a result."""
    if not isinstance(message, dict):
        return ModelResult(request_id, RESULT_FAILED, error="the answer is not a JSON object")
    usage = message.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    input_tokens = _count(usage.get("input_tokens"))
    output_tokens = _count(usage.get("output_tokens"))
    text = None
    content = message.get("content")
    for block in content if isinstance(content, list) else []:
        # Other block types can come first, for example `thinking`.
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            text = block["text"]
            break
    stop_reason = message.get("stop_reason")
    error = ""
    if stop_reason in BAD_STOP_REASONS:
        error = "the model stopped with the stop reason %s" % (stop_reason,)
    elif text is None:
        error = "the answer has no text block"
    if error:
        return ModelResult(
            request_id,
            RESULT_FAILED,
            text=text or "",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            error=error,
        )
    return ModelResult(
        request_id,
        RESULT_SUCCEEDED,
        text=text or "",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _item_result(item: Any, number: int) -> ModelResult:
    """Map one line of the batch results to a result. The key is `custom_id`."""
    if not isinstance(item, dict) or not isinstance(item.get("custom_id"), str):
        raise ProviderError("line %d of the batch results has no custom_id" % (number,))
    request_id = item["custom_id"]
    result = item.get("result")
    result = result if isinstance(result, dict) else {}
    kind = result.get("type")
    if kind == "succeeded":
        return _message_result(request_id, result.get("message"))
    if kind == "errored":
        error_type, message = _error_parts(result.get("error"))
        text = error_type or "error"
        if message:
            text += ": " + message
        return ModelResult(
            request_id, RESULT_FAILED, error=text, retryable=error_type in RETRYABLE_ERROR_TYPES
        )
    if kind == "canceled":
        return ModelResult(request_id, RESULT_CANCELLED)
    if kind == "expired":
        return ModelResult(request_id, RESULT_EXPIRED)
    return ModelResult(request_id, RESULT_FAILED, error="the result type is not known")


def _batch_status(batch_id: str, batch: dict[str, Any]) -> BatchStatus:
    """Map a batch object to a status.

    `ended` means that all requests have a final result. The counts tell which one.
    """
    counts = batch.get("request_counts")
    counts = counts if isinstance(counts, dict) else {}
    pending = _count(counts.get("processing"))
    succeeded = _count(counts.get("succeeded"))
    failed = _count(counts.get("errored"))
    cancelled = _count(counts.get("canceled"))
    expired = _count(counts.get("expired"))
    processing_status = batch.get("processing_status")
    if processing_status in ("in_progress", "canceling"):
        state = BATCH_RUNNING
    elif processing_status == "ended":
        if cancelled:
            state = BATCH_CANCELLED
        elif expired:
            state = BATCH_EXPIRED
        elif failed and not succeeded:
            state = BATCH_FAILED
        else:
            state = BATCH_COMPLETED
    else:
        raise ProviderError("the batch has a processing status that is not known")
    return BatchStatus(
        batch_id=batch_id,
        state=state,
        total=pending + succeeded + failed + cancelled + expired,
        pending=pending,
        succeeded=succeeded,
        failed=failed,
        expired=expired,
        cancelled=cancelled,
    )
