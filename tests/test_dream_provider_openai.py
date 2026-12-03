"""Tests of the OpenAI provider. A fake transport gives the responses. No test uses the network."""
from __future__ import annotations

import contextlib
import copy
import email
import io
import json
import logging
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

from dream.errors import UsageError
from dream.providers.base import (
    AmbiguousSubmitError,
    ModelRequest,
    Provider,
    ProviderError,
)
from dream.providers.http import HttpResponse, TransportError
from dream.providers.openai import KEY_VARIABLE, OpenAIProvider

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "provider_openai"
HOST = "https://api.openai.com"
MODEL = "gpt-5.6-luna"
LABEL = "run-1-extract"
SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def make_key() -> str:
    """Build a key-like string at run time, so that no tracked file holds it."""
    return "-".join(["sk", "unit", "test", "0123456789" * 3])


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_json(name: str) -> dict[str, Any]:
    return json.loads(fixture_bytes(name).decode("utf-8"))


def json_response(data: Any, status: int = 200) -> HttpResponse:
    return HttpResponse(status=status, headers={}, body=json.dumps(data).encode("utf-8"))


def batch_object(**changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(fixture_json("batch_object.json"))
    data.update(changes)
    return data


def make_request(request_id: str, model: str = MODEL, max_output_tokens: int = 400) -> ModelRequest:
    return ModelRequest(
        request_id=request_id,
        model=model,
        system="You are a test.",
        user="user text of " + request_id,
        schema=SCHEMA,
        max_output_tokens=max_output_tokens,
    )


class FakeTransport:
    """A transport that answers from a table. The table key is "METHOD /path".

    A table value is a list. Each call takes the next item. The last item stays.
    An item is an `HttpResponse` or an exception to raise.
    """

    def __init__(self, routes: dict[str, list[Any]]):
        self.routes = {key: list(value) for key, value in routes.items()}
        self.calls: list[dict[str, Any]] = []

    def request(self, method, url, headers=None, body=None, timeout=60.0):
        parts = urllib.parse.urlsplit(url)
        self.calls.append(
            {
                "method": method,
                "url": url,
                "host": "%s://%s" % (parts.scheme, parts.netloc),
                "path": parts.path,
                "query": dict(urllib.parse.parse_qsl(parts.query)),
                "headers": dict(headers or {}),
                "body": body,
            }
        )
        key = "%s %s" % (method, parts.path)
        if key not in self.routes:
            raise AssertionError("the test has no route for " + key)
        items = self.routes[key]
        item = items.pop(0) if len(items) > 1 else items[0]
        if isinstance(item, BaseException):
            raise item
        return item

    def named(self, key: str) -> list[dict[str, Any]]:
        return [call for call in self.calls if "%s %s" % (call["method"], call["path"]) == key]


def parse_multipart(call: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the parts of a multipart form by name."""
    header = ("Content-Type: %s\r\n\r\n" % (call["headers"]["content-type"],)).encode("ascii")
    message = email.message_from_bytes(header + call["body"])
    parts = {}
    for part in message.get_payload():
        name = part.get_param("name", header="content-disposition")
        parts[name] = {"filename": part.get_filename(), "content": part.get_payload(decode=True)}
    return parts


def submit_routes() -> dict[str, list[Any]]:
    return {
        "POST /v1/files": [json_response(fixture_json("file_object.json"))],
        "POST /v1/batches": [json_response(batch_object())],
    }


class OpenAIProviderTests(unittest.TestCase):
    def setUp(self):
        self.key = make_key()
        self.env = {KEY_VARIABLE: self.key}

    def provider(self, routes: dict[str, list[Any]]) -> tuple[OpenAIProvider, FakeTransport]:
        transport = FakeTransport(routes)
        return OpenAIProvider(transport, env=self.env), transport

    # Standard requests.

    def test_standard_request_shape(self):
        provider, transport = self.provider(
            {"POST /v1/responses": [json_response(fixture_json("response_completed.json"))]}
        )
        self.assertIsInstance(provider, Provider)
        result = provider.send(make_request("req-1"))

        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"], HOST + "/v1/responses")
        self.assertEqual(call["headers"]["Authorization"], "Bearer " + self.key)
        self.assertEqual(call["headers"]["content-type"], "application/json")
        body = json.loads(call["body"].decode("utf-8"))
        self.assertEqual(
            body,
            {
                "model": MODEL,
                "instructions": "You are a test.",
                "input": [{"role": "user", "content": "user text of req-1"}],
                "max_output_tokens": 400,
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "dream_output",
                        "schema": SCHEMA,
                        "strict": True,
                    }
                },
            },
        )
        # The reasoning item comes first in the fixture. The text is from the message.
        self.assertEqual(result.request_id, "req-1")
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(json.loads(result.text), {"answer": "standard"})
        self.assertEqual(result.input_tokens, 120)
        self.assertEqual(result.output_tokens, 45)

    def test_standard_request_without_schema_and_small_limit(self):
        provider, transport = self.provider(
            {"POST /v1/responses": [json_response(fixture_json("response_completed.json"))]}
        )
        request = ModelRequest("req-1", MODEL, "system", "user", None, 4)
        provider.send(request)
        body = json.loads(transport.calls[0]["body"].decode("utf-8"))
        self.assertNotIn("text", body)
        # The API minimum of the limit is 16.
        self.assertEqual(body["max_output_tokens"], 16)

    def test_refusal_and_incomplete_are_failed_results(self):
        provider, _ = self.provider(
            {
                "POST /v1/responses": [
                    json_response(fixture_json("response_refusal.json")),
                    json_response(fixture_json("response_incomplete.json")),
                ]
            }
        )
        refusal = provider.send(make_request("req-1"))
        self.assertEqual(refusal.status, "failed")
        self.assertEqual(refusal.text, "")
        self.assertIn("refusal", refusal.error)
        self.assertEqual(refusal.input_tokens, 80)
        incomplete = provider.send(make_request("req-2"))
        self.assertEqual(incomplete.status, "failed")
        self.assertIn("max_output_tokens", incomplete.error)
        self.assertEqual(incomplete.output_tokens, 16)

    def test_retryable_only_for_listed_codes(self):
        def error(status: int, code: str = "", message: str = "") -> HttpResponse:
            return json_response({"error": {"code": code, "message": message}}, status)

        cases = [
            (error(500), True),
            (error(503), True),
            (error(429, "slow_down"), True),
            (error(429, "", "Rate limit reached for requests"), True),
            (error(429, "organization_spend_limit_exceeded", "rate limit"), False),
            (error(429, "credit_balance_exhausted"), False),
            (error(429), False),
            (error(400, "invalid_request"), False),
            (error(401), False),
            (error(403), False),
            (error(502), False),
            (HttpResponse(status=500, headers={}, body=b"not json"), True),
        ]
        for response, expected in cases:
            provider, _ = self.provider({"POST /v1/responses": [response]})
            with self.assertRaises(ProviderError) as caught:
                provider.send(make_request("req-1"))
            self.assertEqual(caught.exception.retryable, expected, str(caught.exception))
            self.assertIn("HTTP %d" % (response.status,), str(caught.exception))

    def test_capabilities(self):
        provider, transport = self.provider({})
        for model in ("gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.6-sol"):
            found = provider.capabilities(model)
            self.assertTrue(found.batch)
            self.assertTrue(found.structured_output)
        with self.assertRaises(UsageError) as caught:
            provider.capabilities("no-such-model")
        self.assertIn("no-such-model", str(caught.exception))
        self.assertEqual(transport.calls, [])

    # Batch submit.

    def test_batch_submit_shape(self):
        provider, transport = self.provider(submit_routes())
        requests = [make_request("req-1"), make_request("req-2"), make_request("req-3")]
        batch_id = provider.submit_batch(requests, LABEL)
        self.assertEqual(batch_id, "batch_invented_001")

        # Only the batch endpoints get a call. No standard request.
        self.assertEqual(
            [(call["method"], call["path"]) for call in transport.calls],
            [("POST", "/v1/files"), ("POST", "/v1/batches")],
        )
        upload, create = transport.calls
        self.assertEqual(upload["host"], HOST)
        self.assertEqual(upload["headers"]["Authorization"], "Bearer " + self.key)
        self.assertTrue(upload["headers"]["content-type"].startswith("multipart/form-data; boundary="))
        parts = parse_multipart(upload)
        self.assertEqual(sorted(parts), ["file", "purpose"])
        self.assertEqual(parts["purpose"]["content"], b"batch")
        self.assertTrue(parts["file"]["filename"].endswith(".jsonl"))
        lines = [json.loads(line) for line in parts["file"]["content"].decode("utf-8").splitlines()]
        self.assertEqual([line["custom_id"] for line in lines], ["req-1", "req-2", "req-3"])
        for line in lines:
            self.assertEqual(sorted(line), ["body", "custom_id", "method", "url"])
            self.assertEqual(line["method"], "POST")
            self.assertEqual(line["url"], "/v1/responses")
            self.assertEqual(line["body"]["model"], MODEL)
            self.assertEqual(line["body"]["instructions"], "You are a test.")
            self.assertEqual(
                line["body"]["input"],
                [{"role": "user", "content": "user text of " + line["custom_id"]}],
            )
            self.assertEqual(line["body"]["max_output_tokens"], 400)
            self.assertEqual(line["body"]["text"]["format"]["schema"], SCHEMA)
        self.assertNotIn(self.key.encode("ascii"), upload["body"])

        self.assertEqual(create["headers"]["content-type"], "application/json")
        self.assertEqual(
            json.loads(create["body"].decode("utf-8")),
            {
                "input_file_id": "file-invented-input",
                "endpoint": "/v1/responses",
                "completion_window": "24h",
                "metadata": {"dream_label": LABEL},
            },
        )

    def test_batch_body_equals_standard_body(self):
        request = make_request("req-1")
        provider, transport = self.provider(
            {
                "POST /v1/responses": [json_response(fixture_json("response_completed.json"))],
                **submit_routes(),
            }
        )
        provider.send(request)
        provider.submit_batch([request], LABEL)
        standard = json.loads(transport.calls[0]["body"].decode("utf-8"))
        line = json.loads(parse_multipart(transport.calls[1])["file"]["content"].decode("utf-8"))
        self.assertEqual(line["body"], standard)

    def test_bad_batch_is_refused_before_any_call(self):
        provider, transport = self.provider(submit_routes())
        bad = [
            ([], LABEL),
            ([make_request("req-1"), make_request("req-1")], LABEL),
            ([make_request("req-1"), make_request("req-2", model="gpt-5.6-sol")], LABEL),
            ([make_request("req-1")], ""),
            ([make_request("req-1")], "x" * 513),
        ]
        for requests, label in bad:
            with self.assertRaises(ProviderError):
                provider.submit_batch(requests, label)
        self.assertEqual(transport.calls, [])

    def test_ambiguous_submit_raises(self):
        requests = [make_request("req-1")]
        lost = TransportError("POST https://api.openai.com/v1/batches failed: TimeoutError")

        # A timeout of the batch create: the provider possibly stored the batch.
        routes = submit_routes()
        routes["POST /v1/batches"] = [lost]
        provider, transport = self.provider(routes)
        with self.assertRaises(AmbiguousSubmitError) as caught:
            provider.submit_batch(requests, LABEL)
        self.assertFalse(caught.exception.retryable)
        # The provider does not try the submit again by itself.
        self.assertEqual(len(transport.named("POST /v1/batches")), 1)

        # A connection loss during the file upload.
        routes = submit_routes()
        routes["POST /v1/files"] = [lost]
        provider, transport = self.provider(routes)
        with self.assertRaises(AmbiguousSubmitError):
            provider.submit_batch(requests, LABEL)
        self.assertEqual(transport.named("POST /v1/batches"), [])

        # A server failure of the batch create, and a response with no identifier.
        for response in (json_response({"error": {"code": "server_error"}}, 500), json_response({})):
            routes = submit_routes()
            routes["POST /v1/batches"] = [response]
            provider, _ = self.provider(routes)
            with self.assertRaises(AmbiguousSubmitError):
                provider.submit_batch(requests, LABEL)

        # A clear refusal is not ambiguous.
        routes = submit_routes()
        routes["POST /v1/batches"] = [json_response({"error": {"code": "invalid_request"}}, 400)]
        provider, _ = self.provider(routes)
        with self.assertRaises(ProviderError) as caught:
            provider.submit_batch(requests, LABEL)
        self.assertNotIsInstance(caught.exception, AmbiguousSubmitError)
        self.assertFalse(caught.exception.retryable)

    def test_find_batch_after_lost_response(self):
        # The submit gets no response. The batch exists at the provider.
        routes = submit_routes()
        routes["POST /v1/batches"] = [TransportError("POST failed: TimeoutError")]
        routes["GET /v1/batches"] = [
            json_response(fixture_json("batch_list_page1.json")),
            json_response(fixture_json("batch_list_page2.json")),
        ]
        provider, transport = self.provider(routes)
        with self.assertRaises(AmbiguousSubmitError):
            provider.submit_batch([make_request("req-1")], LABEL)

        lookup = provider.find_batch(LABEL, submitted_after=1796255000.0, request_count=1)
        self.assertEqual(lookup.outcome, "found")
        self.assertEqual(lookup.batch_id, "batch_invented_lost")
        # The batch is on the second page. `after` is the `last_id` of the first page.
        lists = transport.named("GET /v1/batches")
        self.assertEqual(len(lists), 2)
        self.assertEqual(lists[0]["query"], {"limit": "100"})
        self.assertEqual(lists[1]["query"], {"limit": "100", "after": "batch_invented_other_2"})
        # A lookup does not submit again.
        self.assertEqual(len(transport.named("POST /v1/batches")), 1)

    def test_find_batch_none_and_uncertain(self):
        page1 = fixture_json("batch_list_page1.json")
        page2 = fixture_json("batch_list_page2.json")
        routes = {"GET /v1/batches": [json_response(page1), json_response(page2)]}
        provider, _ = self.provider(routes)
        self.assertEqual(provider.find_batch("no-such-label", 0.0, 1).outcome, "none")

        # Two batches with the label: the tool cannot tell which one is correct.
        twice = copy.deepcopy(page2)
        twice["data"][1]["metadata"] = {"dream_label": LABEL}
        provider, _ = self.provider({"GET /v1/batches": [json_response(page1), json_response(twice)]})
        self.assertEqual(provider.find_batch(LABEL, 0.0, 1).outcome, "uncertain")

        # More pages exist and the provider gives no position.
        broken = copy.deepcopy(page1)
        broken["last_id"] = None
        provider, _ = self.provider({"GET /v1/batches": [json_response(broken)]})
        self.assertEqual(provider.find_batch(LABEL, 0.0, 1).outcome, "uncertain")

    # Batch status and results.

    def test_states_mapped(self):
        expected = {
            "validating": "submitted",
            "in_progress": "running",
            "finalizing": "running",
            "cancelling": "running",
            "completed": "completed",
            "failed": "failed",
            "expired": "expired",
            "cancelled": "cancelled",
        }
        counts = {"total": 5, "completed": 2, "failed": 1}
        for provider_state, state in expected.items():
            data = batch_object(status=provider_state, request_counts=counts)
            provider, transport = self.provider(
                {"GET /v1/batches/batch_invented_001": [json_response(data)]}
            )
            status = provider.batch_status("batch_invented_001")
            self.assertEqual(status.state, state, provider_state)
            self.assertEqual(status.batch_id, "batch_invented_001")
            self.assertEqual(status.total, 5)
            self.assertEqual(status.succeeded, 2)
            self.assertEqual(
                status.final, provider_state in ("completed", "failed", "expired", "cancelled")
            )
            self.assertEqual(
                status.pending + status.succeeded + status.failed + status.expired + status.cancelled,
                5,
            )
            self.assertEqual(transport.calls[0]["method"], "GET")
        self.assertEqual(status.cancelled, 2)

        running = batch_object(status="in_progress", request_counts=counts)
        provider, _ = self.provider({"GET /v1/batches/batch_invented_001": [json_response(running)]})
        self.assertEqual(provider.batch_status("batch_invented_001").pending, 2)

        unknown = batch_object(status="some_new_state")
        provider, _ = self.provider({"GET /v1/batches/batch_invented_001": [json_response(unknown)]})
        with self.assertRaises(ProviderError):
            provider.batch_status("batch_invented_001")

    def test_results_matched_by_request_id(self):
        data = batch_object(
            status="completed",
            output_file_id="file-invented-output",
            request_counts={"total": 3, "completed": 3, "failed": 0},
        )
        provider, transport = self.provider(
            {
                "GET /v1/batches/batch_invented_001": [json_response(data)],
                "GET /v1/files/file-invented-output/content": [
                    HttpResponse(status=200, headers={}, body=fixture_bytes("batch_output.jsonl"))
                ],
            }
        )
        results = provider.batch_results("batch_invented_001")
        # The file has the lines in the order req-3, req-1, req-2.
        by_id = {result.request_id: result for result in results}
        self.assertEqual(sorted(by_id), ["req-1", "req-2", "req-3"])
        self.assertEqual(len(results), 3)
        for number in (1, 2, 3):
            result = by_id["req-%d" % (number,)]
            self.assertEqual(result.status, "succeeded")
            self.assertEqual(result.text, "answer for req-%d" % (number,))
            self.assertEqual(result.input_tokens, 30 + number)
            self.assertEqual(result.output_tokens, 10 + number)
        self.assertEqual(
            transport.calls[-1]["headers"]["Authorization"], "Bearer " + self.key
        )

    def test_error_and_expired_items_mapped(self):
        data = batch_object(
            status="expired",
            output_file_id="file-invented-output",
            error_file_id="file-invented-errors",
            request_counts={"total": 5, "completed": 3, "failed": 2},
        )
        provider, _ = self.provider(
            {
                "GET /v1/batches/batch_invented_001": [json_response(data)],
                "GET /v1/files/file-invented-output/content": [
                    HttpResponse(status=200, headers={}, body=fixture_bytes("batch_output.jsonl"))
                ],
                "GET /v1/files/file-invented-errors/content": [
                    HttpResponse(status=200, headers={}, body=fixture_bytes("batch_errors.jsonl"))
                ],
            }
        )
        by_id = {result.request_id: result for result in provider.batch_results("batch_invented_001")}
        self.assertEqual(sorted(by_id), ["req-1", "req-2", "req-3", "req-4", "req-5"])
        self.assertEqual(by_id["req-1"].status, "succeeded")
        self.assertEqual(by_id["req-4"].status, "failed")
        self.assertIn("invalid_request", by_id["req-4"].error)
        self.assertEqual(by_id["req-4"].text, "")
        self.assertFalse(by_id["req-4"].retryable)
        self.assertEqual(by_id["req-5"].status, "expired")
        self.assertEqual(by_id["req-5"].text, "")

    def test_output_line_with_http_error_is_failed(self):
        line = {
            "id": "batch_req_invented_9",
            "custom_id": "req-9",
            "response": {"status_code": 500, "request_id": "invented", "body": {"error": {"code": "server_error"}}},
            "error": None,
        }
        data = batch_object(status="completed", output_file_id="file-invented-output")
        provider, _ = self.provider(
            {
                "GET /v1/batches/batch_invented_001": [json_response(data)],
                "GET /v1/files/file-invented-output/content": [
                    HttpResponse(status=200, headers={}, body=json.dumps(line).encode("utf-8"))
                ],
            }
        )
        (result,) = provider.batch_results("batch_invented_001")
        self.assertEqual(result.request_id, "req-9")
        self.assertEqual(result.status, "failed")
        self.assertTrue(result.retryable)
        self.assertIn("HTTP 500", result.error)

    def test_line_without_identifier_is_an_error(self):
        data = batch_object(status="completed", output_file_id="file-invented-output")
        for body in (b'{"response": null, "error": null}\n', b"not json\n"):
            provider, _ = self.provider(
                {
                    "GET /v1/batches/batch_invented_001": [json_response(data)],
                    "GET /v1/files/file-invented-output/content": [
                        HttpResponse(status=200, headers={}, body=body)
                    ],
                }
            )
            with self.assertRaises(ProviderError):
                provider.batch_results("batch_invented_001")

    def test_cancel_and_cancelled_results(self):
        cancelling = batch_object(status="cancelling", request_counts={"total": 4, "completed": 3, "failed": 0})
        cancelled = batch_object(
            status="cancelled",
            output_file_id="file-invented-output",
            request_counts={"total": 4, "completed": 3, "failed": 0},
        )
        input_lines = "".join(
            json.dumps({"custom_id": "req-%d" % (n,), "method": "POST", "url": "/v1/responses", "body": {}}) + "\n"
            for n in (1, 2, 3, 4)
        ).encode("utf-8")
        provider, transport = self.provider(
            {
                "POST /v1/batches/batch_invented_001/cancel": [json_response({})],
                "GET /v1/batches/batch_invented_001": [json_response(cancelling), json_response(cancelled)],
                "GET /v1/files/file-invented-output/content": [
                    HttpResponse(status=200, headers={}, body=fixture_bytes("batch_output.jsonl"))
                ],
                "GET /v1/files/file-invented-input/content": [
                    HttpResponse(status=200, headers={}, body=input_lines)
                ],
            }
        )
        status = provider.cancel_batch("batch_invented_001")
        self.assertEqual(status.state, "running")
        self.assertEqual(len(transport.named("POST /v1/batches/batch_invented_001/cancel")), 1)

        # A request with no line in the output file and in the error file was cancelled.
        by_id = {result.request_id: result for result in provider.batch_results("batch_invented_001")}
        self.assertEqual(sorted(by_id), ["req-1", "req-2", "req-3", "req-4"])
        self.assertEqual(by_id["req-4"].status, "cancelled")
        self.assertEqual(by_id["req-2"].status, "succeeded")

    def test_cancelled_results_without_input_file(self):
        cancelled = batch_object(status="cancelled", output_file_id="file-invented-output")
        provider, _ = self.provider(
            {
                "GET /v1/batches/batch_invented_001": [json_response(cancelled)],
                "GET /v1/files/file-invented-output/content": [
                    HttpResponse(status=200, headers={}, body=fixture_bytes("batch_output.jsonl"))
                ],
                "GET /v1/files/file-invented-input/content": [json_response({"error": {}}, 404)],
            }
        )
        results = provider.batch_results("batch_invented_001")
        self.assertEqual(sorted(result.request_id for result in results), ["req-1", "req-2", "req-3"])

    # The key.

    def test_key_never_in_error_or_log(self):
        key = self.key
        records: list[str] = []

        class Collect(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage() + repr(record.args))

        handler = Collect(level=logging.DEBUG)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, old_level)
        self.addCleanup(root.removeHandler, handler)

        # The provider repeats the key in each field of its error body.
        echo = {"error": {"code": key, "message": "Incorrect key: " + key, "type": key, "param": key}}
        error_line = {"custom_id": "req-1", "response": None, "error": {"code": key, "message": "bad " + key}}
        http_line = {
            "custom_id": "req-2",
            "response": {"status_code": 401, "request_id": key, "body": echo},
            "error": None,
        }
        refusal = fixture_json("response_refusal.json")
        refusal["output"][0]["content"][0]["refusal"] = "I will not use " + key
        refusal_line = {
            "custom_id": "req-3",
            "response": {"status_code": 200, "request_id": "invented", "body": refusal},
            "error": None,
        }
        file_body = "".join(json.dumps(line) + "\n" for line in (error_line, http_line, refusal_line))
        data = batch_object(status="completed", output_file_id="file-invented-output")
        texts: list[str] = []
        output = io.StringIO()

        def run(call, routes) -> None:
            provider, _ = self.provider(routes)
            try:
                value = call(provider)
            except ProviderError as exc:
                texts.append(str(exc))
                texts.append(repr(exc))
                texts.append(repr(exc.__cause__) + repr(exc.__context__))
            else:
                texts.append(repr(value))

        request = make_request("req-1")
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            for status in (400, 401, 429, 500):
                run(lambda p: p.send(request), {"POST /v1/responses": [json_response(echo, status)]})
                run(
                    lambda p: p.submit_batch([request], LABEL),
                    {"POST /v1/files": [json_response(echo, status)]},
                )
                routes = submit_routes()
                routes["POST /v1/batches"] = [json_response(echo, status)]
                run(lambda p: p.submit_batch([request], LABEL), routes)
                run(lambda p: p.find_batch(LABEL, 0.0, 1), {"GET /v1/batches": [json_response(echo, status)]})
                run(
                    lambda p: p.batch_status("batch_invented_001"),
                    {"GET /v1/batches/batch_invented_001": [json_response(echo, status)]},
                )
                run(
                    lambda p: p.cancel_batch("batch_invented_001"),
                    {"POST /v1/batches/batch_invented_001/cancel": [json_response(echo, status)]},
                )
            run(lambda p: p.send(request), {"POST /v1/responses": [json_response(refusal)]})
            run(
                lambda p: p.send(request),
                {"POST /v1/responses": [TransportError("POST https://api.openai.com/v1/responses failed: TimeoutError")]},
            )
            routes = submit_routes()
            routes["POST /v1/batches"] = [TransportError("POST failed: TimeoutError")]
            run(lambda p: p.submit_batch([request], LABEL), routes)
            run(
                lambda p: p.batch_results("batch_invented_001"),
                {
                    "GET /v1/batches/batch_invented_001": [json_response(data)],
                    "GET /v1/files/file-invented-output/content": [
                        HttpResponse(status=200, headers={}, body=file_body.encode("utf-8"))
                    ],
                },
            )

        self.assertEqual(len(texts), 24 * 3 + 2 * 3 + 2)
        for text in texts:
            self.assertNotIn(key, text)
        # The three results of the file came back, and they are failed results.
        self.assertEqual(texts[-1].count("status='failed'"), 3)
        self.assertNotIn(key, output.getvalue())
        self.assertNotIn(key, "\n".join(records))
        # The provider object does not hold the key in its text form.
        provider, _ = self.provider({})
        self.assertNotIn(key, repr(provider))
        self.assertNotIn(key, str(vars(provider).get("_timeout")))

    def test_missing_key_is_clear_error(self):
        request = make_request("req-1")
        calls = [
            lambda p: p.send(request),
            lambda p: p.submit_batch([request], LABEL),
            lambda p: p.find_batch(LABEL, 0.0, 1),
            lambda p: p.batch_status("batch_invented_001"),
            lambda p: p.batch_results("batch_invented_001"),
            lambda p: p.cancel_batch("batch_invented_001"),
        ]
        for env in ({}, {KEY_VARIABLE: ""}, {KEY_VARIABLE: "   "}):
            for call in calls:
                transport = FakeTransport({})
                provider = OpenAIProvider(transport, env=env)
                with self.assertRaises(UsageError) as caught:
                    call(provider)
                self.assertIn("OPENAI_API_KEY", str(caught.exception))
                self.assertIn("not set", str(caught.exception))
                # No request leaves the machine without a key.
                self.assertEqual(transport.calls, [])

        # A key with a line break cannot go into a header. The message does not show it.
        bad = self.key + "\r\nX-Other: 1" + self.key
        transport = FakeTransport({})
        with self.assertRaises(UsageError) as caught:
            OpenAIProvider(transport, env={KEY_VARIABLE: bad}).send(request)
        self.assertIn("OPENAI_API_KEY", str(caught.exception))
        self.assertNotIn(self.key, str(caught.exception))
        self.assertEqual(transport.calls, [])

    def test_key_comes_from_the_process_environment_by_default(self):
        import os
        from unittest import mock

        transport = FakeTransport(
            {"POST /v1/responses": [json_response(fixture_json("response_completed.json"))]}
        )
        with mock.patch.dict(os.environ, {KEY_VARIABLE: self.key}):
            OpenAIProvider(transport).send(make_request("req-1"))
        self.assertEqual(transport.calls[0]["headers"]["Authorization"], "Bearer " + self.key)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(KEY_VARIABLE, None)
            with self.assertRaises(UsageError):
                OpenAIProvider(FakeTransport({})).send(make_request("req-1"))


if __name__ == "__main__":
    unittest.main()
