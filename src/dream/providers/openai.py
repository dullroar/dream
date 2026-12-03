"""The OpenAI provider. It calls the official REST API through the injected transport.

All API facts in this module (endpoints, headers, fields, states, limits and status
codes) come from the section "OpenAI" of `docs/research/providers.md`. Change the record
first, then this module.

The API key is read from the environment for each call. It goes only into the
`Authorization` header. This module does not log, and each provider text that goes into
an error message is cleaned of the key first.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import uuid
from typing import Any, Mapping, Sequence

from dream.errors import UsageError
from dream.providers.base import (
    BATCH_CANCELLED,
    BATCH_COMPLETED,
    BATCH_EXPIRED,
    BATCH_FAILED,
    BATCH_RUNNING,
    BATCH_SUBMITTED,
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

BASE_URL = "https://api.openai.com"
KEY_VARIABLE = "OPENAI_API_KEY"

RESPONSES_PATH = "/v1/responses"
FILES_PATH = "/v1/files"
BATCHES_PATH = "/v1/batches"

# The capability table. Each model page lists the Batch endpoint and structured outputs.
MODEL_CAPABILITIES: dict[str, Capabilities] = {
    "gpt-5.6-luna": Capabilities(batch=True, structured_output=True),
    "gpt-5.6-terra": Capabilities(batch=True, structured_output=True),
    "gpt-5.6-sol": Capabilities(batch=True, structured_output=True),
}

# The provider state of a batch, and the state that the tool uses.
STATE_MAP: dict[str, str] = {
    "validating": BATCH_SUBMITTED,
    "in_progress": BATCH_RUNNING,
    "finalizing": BATCH_RUNNING,
    "cancelling": BATCH_RUNNING,
    "completed": BATCH_COMPLETED,
    "failed": BATCH_FAILED,
    "expired": BATCH_EXPIRED,
    "cancelled": BATCH_CANCELLED,
}

# Status codes that are safe to retry. A 429 is safe only for a request rate limit.
RETRYABLE_STATUSES = (500, 503)
RATE_LIMIT_STATUS = 429
RATE_LIMIT_RETRY_CODE = "slow_down"
# A 429 with one of these codes does not clear by itself.
NO_RETRY_CODES = (
    "credit_balance_exhausted",
    "organization_spend_limit_exceeded",
    "project_spend_limit_exceeded",
    "api_key_spend_limit_exceeded",
    "organization_usage_limit_exceeded",
)

EXPIRED_CODE = "batch_expired"

# Limits from the record.
MIN_OUTPUT_TOKENS = 16
MAX_BATCH_REQUESTS = 50_000
MAX_BATCH_BYTES = 200_000_000
MAX_METADATA_VALUE = 512
LIST_PAGE_SIZE = 100
# A stop for a list that does not end. 1000 pages hold 100,000 batches.
MAX_LIST_PAGES = 1000

COMPLETION_WINDOW = "24h"
LABEL_KEY = "dream_label"
SCHEMA_NAME = "dream_output"
INPUT_FILE_NAME = "dream-batch.jsonl"

MAX_ERROR_TEXT = 300


def _clean(text: Any, secret: str) -> str:
    """Return provider text that is safe for an error message: no key, one line, short."""
    if not isinstance(text, str):
        return ""
    if secret:
        text = text.replace(secret, "[removed]")
    text = " ".join(text.split())
    if len(text) > MAX_ERROR_TEXT:
        text = text[:MAX_ERROR_TEXT] + "..."
    return text


def _count(value: Any) -> int:
    """Return a count from provider data. A value that is not a count gives 0."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _is_retryable(status: int, code: str, message: str) -> bool:
    if status in RETRYABLE_STATUSES:
        return True
    if status == RATE_LIMIT_STATUS:
        if code in NO_RETRY_CODES:
            return False
        return code == RATE_LIMIT_RETRY_CODE or "rate limit" in message.lower()
    return False


def _error_fields(data: Any) -> tuple[str, str]:
    """Return `error.code` and `error.message` of an error body. Each can be empty."""
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return "", ""
    code = error.get("code")
    message = error.get("message")
    return (code if isinstance(code, str) else "", message if isinstance(message, str) else "")


def _request_body(request: ModelRequest) -> dict[str, Any]:
    """Build the body of one Responses request. It is the same for both modes."""
    body: dict[str, Any] = {
        "model": request.model,
        "instructions": request.system,
        "input": [{"role": "user", "content": request.user}],
        # The API refuses a limit below its minimum.
        "max_output_tokens": max(request.max_output_tokens, MIN_OUTPUT_TOKENS),
    }
    if request.schema is not None:
        body["text"] = {
            "format": {
                "type": "json_schema",
                "name": SCHEMA_NAME,
                "schema": request.schema,
                "strict": True,
            }
        }
    return body


def _multipart(fields: Sequence[tuple[str, str]], file_name: str, content: bytes) -> tuple[str, bytes]:
    """Build a multipart form with text parts and one part `file`.

    Return the value of the content type header and the body.
    """
    boundary = "dream-" + uuid.uuid4().hex
    while boundary.encode("ascii") in content:
        boundary = "dream-" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(
            (
                "--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                % (boundary, name, value)
            ).encode("utf-8")
        )
    chunks.append(
        (
            "--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n" % (boundary, file_name)
        ).encode("utf-8")
    )
    chunks.append(content)
    chunks.append(("\r\n--%s--\r\n" % (boundary,)).encode("ascii"))
    return "multipart/form-data; boundary=" + boundary, b"".join(chunks)


class OpenAIProvider(Provider):
    """The provider for the OpenAI Responses API and Batch API.

    `env` is the environment to read the key from. The default is `os.environ`.
    """

    name = "openai"

    def __init__(
        self,
        transport: HttpTransport,
        env: Mapping[str, str] | None = None,
        timeout: float = 600.0,
    ):
        self._transport = transport
        self._env = env
        self._timeout = timeout

    # The provider interface.

    def capabilities(self, model: str) -> Capabilities:
        found = MODEL_CAPABILITIES.get(model)
        if found is None:
            raise UsageError(
                "the provider %s does not know the model %r. Known models: %s"
                % (self.name, model, ", ".join(sorted(MODEL_CAPABILITIES)))
            )
        return found

    def send(self, request: ModelRequest) -> ModelResult:
        secret = self._secret()
        payload = json.dumps(_request_body(request)).encode("utf-8")
        response = self._call(secret, "POST", RESPONSES_PATH, payload, "application/json")
        data = self._json(secret, response, "POST " + RESPONSES_PATH)
        return self._result(request.request_id, data, secret)

    def submit_batch(self, requests: Sequence[ModelRequest], label: str) -> str:
        requests = list(requests)
        content = self._batch_file(requests, label)
        secret = self._secret()
        content_type, form = _multipart([("purpose", "batch")], INPUT_FILE_NAME, content)
        try:
            response = self._call(secret, "POST", FILES_PATH, form, content_type)
        except TransportError:
            raise AmbiguousSubmitError(
                "the upload of the batch file got no response. The result of the submit is not known"
            ) from None
        # No batch exists before the second call. A failure here is a clear failure.
        file_id = self._json(secret, response, "POST " + FILES_PATH).get("id")
        if not isinstance(file_id, str) or not file_id:
            raise ProviderError("OpenAI: POST %s gave no file identifier" % (FILES_PATH,))

        create = {
            "input_file_id": file_id,
            "endpoint": RESPONSES_PATH,
            "completion_window": COMPLETION_WINDOW,
            "metadata": {LABEL_KEY: label},
        }
        payload = json.dumps(create).encode("utf-8")
        try:
            response = self._call(secret, "POST", BATCHES_PATH, payload, "application/json")
        except TransportError:
            raise AmbiguousSubmitError(
                "the batch create got no response. The result of the submit is not known"
            ) from None
        if response.status >= 500:
            # The server failed after it got the request. It possibly stored the batch.
            raise AmbiguousSubmitError(
                "the batch create gave HTTP %d. The result of the submit is not known"
                % (response.status,)
            )
        self._check(secret, response, "POST " + BATCHES_PATH)
        try:
            batch_id = json.loads(response.body.decode("utf-8")).get("id")
        except (ValueError, AttributeError):
            batch_id = None
        if not isinstance(batch_id, str) or not batch_id:
            raise AmbiguousSubmitError(
                "the batch create gave no batch identifier. The result of the submit is not known"
            )
        return batch_id

    def find_batch(self, label: str, submitted_after: float, request_count: int) -> BatchLookup:
        # The provider stores the label in `metadata`. The list has no filter and no
        # documented order, thus read all pages.
        secret = self._secret()
        matches: list[str] = []
        after = ""
        for _ in range(MAX_LIST_PAGES):
            query = {"limit": str(LIST_PAGE_SIZE)}
            if after:
                query["after"] = after
            path = BATCHES_PATH + "?" + urllib.parse.urlencode(query)
            response = self._call(secret, "GET", path)
            page = self._json(secret, response, "GET " + BATCHES_PATH)
            items = page.get("data")
            if not isinstance(items, list):
                raise ProviderError("OpenAI: GET %s gave no list of batches" % (BATCHES_PATH,))
            for item in items:
                if not isinstance(item, dict):
                    continue
                metadata = item.get("metadata")
                if isinstance(metadata, dict) and metadata.get(LABEL_KEY) == label:
                    batch_id = item.get("id")
                    if not isinstance(batch_id, str) or not batch_id:
                        return BatchLookup.uncertain()
                    matches.append(batch_id)
            if page.get("has_more") is not True:
                break
            after = page.get("last_id")
            if not isinstance(after, str) or not after:
                # More pages exist and the provider did not give the position.
                return BatchLookup.uncertain()
        else:
            return BatchLookup.uncertain()
        if not matches:
            return BatchLookup.none()
        if len(matches) > 1:
            return BatchLookup.uncertain()
        return BatchLookup.found(matches[0])

    def batch_status(self, batch_id: str) -> BatchStatus:
        secret = self._secret()
        return self._status(batch_id, self._get_batch(secret, batch_id))

    def batch_results(self, batch_id: str) -> list[ModelResult]:
        secret = self._secret()
        batch = self._get_batch(secret, batch_id)
        results: dict[str, ModelResult] = {}
        for field in ("output_file_id", "error_file_id"):
            file_id = batch.get(field)
            if not isinstance(file_id, str) or not file_id:
                continue
            for line in self._file_lines(secret, file_id):
                result = self._line_result(line, secret)
                # The identifier is the key. The position of a line has no meaning.
                results.setdefault(result.request_id, result)
        if STATE_MAP.get(batch.get("status")) == BATCH_CANCELLED:
            # After a cancel, a request with no line in the two files was cancelled.
            for request_id in self._input_ids(secret, batch):
                results.setdefault(request_id, ModelResult(request_id, RESULT_CANCELLED))
        return list(results.values())

    def cancel_batch(self, batch_id: str) -> BatchStatus:
        secret = self._secret()
        path = "%s/%s/cancel" % (BATCHES_PATH, urllib.parse.quote(batch_id, safe=""))
        response = self._call(secret, "POST", path)
        self._check(secret, response, "POST %s/{id}/cancel" % (BATCHES_PATH,))
        # The record does not give the body of the cancel response. Read the batch.
        return self._status(batch_id, self._get_batch(secret, batch_id))

    # Internal.

    def _secret(self) -> str:
        env = self._env if self._env is not None else os.environ
        value = (env.get(KEY_VARIABLE) or "").strip()
        if not value:
            raise UsageError(
                "the environment variable %s is not set. Set it to the API key of the provider %s"
                % (KEY_VARIABLE, self.name)
            )
        if not value.isascii() or not value.isprintable() or " " in value:
            raise UsageError(
                "the value of the environment variable %s is not a valid API key" % (KEY_VARIABLE,)
            )
        return value

    def _call(
        self,
        secret: str,
        method: str,
        path: str,
        body: bytes | None = None,
        content_type: str = "",
    ) -> HttpResponse:
        headers = {"Authorization": "Bearer " + secret}
        if content_type:
            headers["content-type"] = content_type
        return self._transport.request(
            method, BASE_URL + path, headers=headers, body=body, timeout=self._timeout
        )

    def _check(self, secret: str, response: HttpResponse, what: str) -> None:
        """Raise `ProviderError` for a status that is not 2xx. `what` has no identifier."""
        if 200 <= response.status < 300:
            return
        try:
            data = json.loads(response.body.decode("utf-8"))
        except ValueError:
            data = None
        code, message = _error_fields(data)
        text = "OpenAI: %s gave HTTP %d" % (what, response.status)
        if code:
            text += " (code %s)" % (_clean(code, secret),)
        raise ProviderError(text, retryable=_is_retryable(response.status, code, message))

    def _json(self, secret: str, response: HttpResponse, what: str) -> dict[str, Any]:
        self._check(secret, response, what)
        try:
            data = json.loads(response.body.decode("utf-8"))
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ProviderError("OpenAI: %s gave a body that is not a JSON object" % (what,))
        return data

    def _get_batch(self, secret: str, batch_id: str) -> dict[str, Any]:
        path = "%s/%s" % (BATCHES_PATH, urllib.parse.quote(batch_id, safe=""))
        response = self._call(secret, "GET", path)
        return self._json(secret, response, "GET %s/{id}" % (BATCHES_PATH,))

    def _file_content(self, secret: str, file_id: str) -> bytes:
        path = "%s/%s/content" % (FILES_PATH, urllib.parse.quote(file_id, safe=""))
        response = self._call(secret, "GET", path)
        self._check(secret, response, "GET %s/{id}/content" % (FILES_PATH,))
        return response.body

    def _file_lines(self, secret: str, file_id: str) -> list[dict[str, Any]]:
        lines: list[dict[str, Any]] = []
        try:
            text = self._file_content(secret, file_id).decode("utf-8")
            for raw in text.splitlines():
                if raw.strip():
                    lines.append(json.loads(raw))
        except ValueError:
            raise ProviderError("OpenAI: a result file has a line that is not JSON") from None
        for line in lines:
            if not isinstance(line, dict) or not isinstance(line.get("custom_id"), str):
                # Without the identifier, no request owns the line. Do not guess.
                raise ProviderError("OpenAI: a result file has a line with no custom_id")
        return lines

    def _input_ids(self, secret: str, batch: dict[str, Any]) -> list[str]:
        """Return the request identifiers of the input file. A failure gives no identifier.

        Then the cancelled requests are not in the results, which the interface permits.
        """
        file_id = batch.get("input_file_id")
        if not isinstance(file_id, str) or not file_id:
            return []
        try:
            return [line["custom_id"] for line in self._file_lines(secret, file_id)]
        except TransportError:
            raise
        except ProviderError:
            return []

    def _batch_file(self, requests: list[ModelRequest], label: str) -> bytes:
        """Check the requests and the label, and build the JSON Lines input file."""
        if not requests:
            raise ProviderError("a batch must have one request or more")
        if len(requests) > MAX_BATCH_REQUESTS:
            raise ProviderError("a batch must not have more than %d requests" % (MAX_BATCH_REQUESTS,))
        ids = [request.request_id for request in requests]
        if len(set(ids)) != len(ids):
            raise ProviderError("a batch must not have the same request_id two times")
        if len({request.model for request in requests}) != 1:
            raise ProviderError("all requests of one batch must use the same model")
        if not isinstance(label, str) or not label or len(label) > MAX_METADATA_VALUE:
            raise ProviderError(
                "the batch label must have 1 to %d characters" % (MAX_METADATA_VALUE,)
            )
        lines = [
            json.dumps(
                {
                    "custom_id": request.request_id,
                    "method": "POST",
                    "url": RESPONSES_PATH,
                    "body": _request_body(request),
                }
            )
            for request in requests
        ]
        content = ("\n".join(lines) + "\n").encode("utf-8")
        if len(content) > MAX_BATCH_BYTES:
            raise ProviderError("the batch file is larger than %d bytes" % (MAX_BATCH_BYTES,))
        return content

    def _status(self, batch_id: str, batch: dict[str, Any]) -> BatchStatus:
        provider_state = batch.get("status")
        state = STATE_MAP.get(provider_state) if isinstance(provider_state, str) else None
        if state is None:
            raise ProviderError("OpenAI: the batch has a state that the tool does not know")
        counts = batch.get("request_counts")
        counts = counts if isinstance(counts, dict) else {}
        total = _count(counts.get("total"))
        succeeded = _count(counts.get("completed"))
        failed = _count(counts.get("failed"))
        # The provider counts only `total`, `completed` and `failed`. The remainder is
        # pending while the batch runs. In a final state it gets the name of the state.
        rest = max(0, total - succeeded - failed)
        pending = expired = cancelled = 0
        if state == BATCH_EXPIRED:
            expired = rest
        elif state == BATCH_CANCELLED:
            cancelled = rest
        elif state == BATCH_FAILED:
            failed += rest
        else:
            pending = rest
        return BatchStatus(
            batch_id=batch_id,
            state=state,
            total=total,
            pending=pending,
            succeeded=succeeded,
            failed=failed,
            expired=expired,
            cancelled=cancelled,
        )

    def _line_result(self, line: dict[str, Any], secret: str) -> ModelResult:
        """Map one line of an output file or an error file to a result."""
        request_id = line["custom_id"]
        error = line.get("error")
        if isinstance(error, dict):
            code, message = _error_fields(line)
            if code == EXPIRED_CODE:
                return ModelResult(request_id, RESULT_EXPIRED, error=EXPIRED_CODE)
            text = ": ".join(part for part in (_clean(code, secret), _clean(message, secret)) if part)
            return ModelResult(request_id, RESULT_FAILED, error=text or "the request failed")
        response = line.get("response")
        if not isinstance(response, dict):
            return ModelResult(request_id, RESULT_FAILED, error="the line has no response")
        status = response.get("status_code")
        body = response.get("body")
        if status != 200:
            code, message = _error_fields(body)
            text = "HTTP %s" % (status if isinstance(status, int) else "status unknown",)
            if code:
                text += " (code %s)" % (_clean(code, secret),)
            retryable = isinstance(status, int) and _is_retryable(status, code, message)
            return ModelResult(request_id, RESULT_FAILED, error=text, retryable=retryable)
        return self._result(request_id, body, secret)

    def _result(self, request_id: str, body: Any, secret: str) -> ModelResult:
        """Map one Responses object to a result."""
        if not isinstance(body, dict):
            return ModelResult(request_id, RESULT_FAILED, error="the response is not a JSON object")
        usage = body.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        input_tokens = _count(usage.get("input_tokens"))
        output_tokens = _count(usage.get("output_tokens"))

        def failed(error: str) -> ModelResult:
            return ModelResult(
                request_id,
                RESULT_FAILED,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                error=error,
            )

        texts: list[str] = []
        refusals: list[str] = []
        output = body.get("output")
        # Other item types can come before the message, for example `reasoning`.
        for item in output if isinstance(output, list) else []:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            parts = item.get("content")
            for part in parts if isinstance(parts, list) else []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                    texts.append(part["text"])
                elif part.get("type") == "refusal":
                    refusals.append(_clean(part.get("refusal"), secret))
        status = body.get("status")
        if refusals:
            return failed(("refusal: " + " ".join(refusals)).strip())
        if status == "incomplete":
            details = body.get("incomplete_details")
            reason = details.get("reason") if isinstance(details, dict) else ""
            return failed(("incomplete: " + _clean(reason, secret)).strip())
        if status != "completed":
            code, _message = _error_fields(body)
            text = "the response status is %s" % (_clean(status, secret) or "unknown",)
            if code:
                text += " (code %s)" % (_clean(code, secret),)
            return failed(text)
        if not texts:
            return failed("the response has no output text")
        return ModelResult(
            request_id,
            RESULT_SUCCEEDED,
            text="".join(texts),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
