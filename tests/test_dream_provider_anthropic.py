"""Tests of the Anthropic provider. A fake transport gives the responses. No network."""
from __future__ import annotations

import copy
import json
import logging
import unittest
from datetime import datetime
from pathlib import Path

from dream.errors import UsageError
from dream.providers.anthropic import (
    API_VERSION,
    KEY_VARIABLE,
    MAX_LIST_PAGES,
    AnthropicProvider,
)
from dream.providers.base import (
    BATCH_CANCELLED,
    BATCH_COMPLETED,
    BATCH_EXPIRED,
    BATCH_FAILED,
    BATCH_RUNNING,
    LOOKUP_FOUND,
    LOOKUP_NONE,
    LOOKUP_UNCERTAIN,
    BatchLookup,
    RESULT_CANCELLED,
    RESULT_EXPIRED,
    RESULT_FAILED,
    RESULT_SUCCEEDED,
    AmbiguousSubmitError,
    ModelRequest,
    ProviderError,
)
from dream.providers.http import HttpResponse, TransportError

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "provider_anthropic"
MODEL = "claude-haiku-5-5"
SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}
# The values of `created_at` of the two batches in `batch_list.json`.
CREATED_NEW = "2026-11-20T18:37:24.100435+00:00"
CREATED_OLD = "2026-11-19T09:00:00+00:00"


def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _fake_key() -> str:
    # Built at run time, so that no secret-like string is in a tracked file.
    return "-".join(["sk", "ant", "test"]) + "-" + "Zq7" * 8


def _request(request_id: str = "req-a", schema: dict | None = SCHEMA) -> ModelRequest:
    return ModelRequest(
        request_id=request_id,
        model=MODEL,
        system="Invented system text.",
        user="Invented user text for " + request_id,
        schema=schema,
        max_output_tokens=2048,
    )


class FakeTransport:
    """Record each request and give the next prepared response, or raise it."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def request(self, method, url, headers=None, body=None, timeout=60.0):
        self.calls.append(
            {"method": method, "url": url, "headers": dict(headers or {}), "body": body}
        )
        if not self.responses:
            raise AssertionError("the test prepared no response for %s %s" % (method, url))
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def _ok(body: bytes) -> HttpResponse:
    return HttpResponse(200, {"request-id": "req_invented00"}, body)


def _batch(processing_status: str, **counts: int) -> HttpResponse:
    data = json.loads(_fixture("batch.json"))
    data["processing_status"] = processing_status
    data["request_counts"] = {
        "processing": 0,
        "succeeded": 0,
        "errored": 0,
        "canceled": 0,
        "expired": 0,
    }
    data["request_counts"].update(counts)
    return _ok(json.dumps(data).encode("utf-8"))


def _epoch(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def _list_page(batches: list, has_more: bool = False, last_id: str | None = None) -> HttpResponse:
    page = {"data": batches, "has_more": has_more, "first_id": None, "last_id": last_id}
    return _ok(json.dumps(page).encode("utf-8"))


class AnthropicProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.key = _fake_key()
        self.environ = {KEY_VARIABLE: self.key}

    def _provider(self, *responses) -> tuple[AnthropicProvider, FakeTransport]:
        transport = FakeTransport(*responses)
        return AnthropicProvider(transport, environ=self.environ), transport

    def test_standard_request_shape(self) -> None:
        provider, transport = self._provider(_ok(_fixture("message.json")))
        result = provider.send(_request())
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(
            call["headers"],
            {
                "x-api-key": self.key,
                "anthropic-version": API_VERSION,
                "content-type": "application/json",
            },
        )
        self.assertEqual(
            json.loads(call["body"]),
            {
                "model": MODEL,
                "max_tokens": 2048,
                "system": "Invented system text.",
                "messages": [{"role": "user", "content": "Invented user text for req-a"}],
                "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
            },
        )
        # The text block comes after a thinking block in the fixture.
        self.assertEqual(result.status, RESULT_SUCCEEDED)
        self.assertEqual(result.request_id, "req-a")
        self.assertEqual(json.loads(result.text), {"answer": "invented"})
        self.assertEqual((result.input_tokens, result.output_tokens), (120, 45))

    def test_standard_request_without_schema(self) -> None:
        provider, transport = self._provider(_ok(_fixture("message.json")))
        provider.send(_request(schema=None))
        body = json.loads(transport.calls[0]["body"])
        self.assertNotIn("output_config", body)
        # The current models reject these fields.
        for name in ("temperature", "top_p", "top_k", "thinking", "tool_choice", "stream"):
            self.assertNotIn(name, body)

    def test_bad_stop_reason_is_failed_result(self) -> None:
        for stop_reason in ("max_tokens", "refusal"):
            message = json.loads(_fixture("message.json"))
            message["stop_reason"] = stop_reason
            provider, _ = self._provider(_ok(json.dumps(message).encode("utf-8")))
            result = provider.send(_request())
            self.assertEqual(result.status, RESULT_FAILED)
            self.assertIn(stop_reason, result.error)
            # The tokens are billed.
            self.assertEqual((result.input_tokens, result.output_tokens), (120, 45))

    def test_batch_submit_shape(self) -> None:
        provider, transport = self._provider(_ok(_fixture("batch.json")))
        requests = [_request("req-a"), _request("req-b"), _request("req-c", schema=None)]
        batch_id = provider.submit_batch(requests, "run-1-extract")
        self.assertEqual(batch_id, "msgbatch_invented01")
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"], "https://api.anthropic.com/v1/messages/batches")
        self.assertEqual(call["headers"]["x-api-key"], self.key)
        self.assertEqual(call["headers"]["anthropic-version"], API_VERSION)
        body = json.loads(call["body"])
        self.assertEqual(list(body), ["requests"])
        self.assertEqual([item["custom_id"] for item in body["requests"]], ["req-a", "req-b", "req-c"])
        for item in body["requests"]:
            self.assertEqual(sorted(item), ["custom_id", "params"])
        self.assertEqual(
            body["requests"][0]["params"],
            {
                "model": MODEL,
                "max_tokens": 2048,
                "system": "Invented system text.",
                "messages": [{"role": "user", "content": "Invented user text for req-a"}],
                "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
            },
        )
        self.assertNotIn("output_config", body["requests"][2]["params"])

    def test_batch_submit_rejects_bad_input_before_any_call(self) -> None:
        provider, transport = self._provider()
        with self.assertRaises(ProviderError):
            provider.submit_batch([], "label")
        with self.assertRaises(ProviderError):
            provider.submit_batch([_request("req-a"), _request("req-a")], "label")
        self.assertEqual(transport.calls, [])

    def test_batch_methods_use_only_batch_endpoints(self) -> None:
        provider, transport = self._provider(
            _ok(_fixture("batch.json")),
            _batch("in_progress", processing=1),
            _ok(_fixture("results.jsonl")),
            # The cancel response is the batch object. Its status can be `in_progress`.
            _batch("in_progress", processing=1),
            _ok(_fixture("batch_list.json")),
        )
        batch_id = provider.submit_batch([_request()], "label")
        provider.batch_status(batch_id)
        provider.batch_results(batch_id)
        status = provider.cancel_batch(batch_id)
        self.assertEqual(status.state, BATCH_RUNNING)
        self.assertEqual((status.total, status.pending), (1, 1))
        provider.find_batch("label", _epoch(CREATED_NEW) - 60.0, 3)
        base = "https://api.anthropic.com/v1/messages/batches"
        self.assertEqual(
            [(call["method"], call["url"]) for call in transport.calls],
            [
                ("POST", base),
                ("GET", base + "/msgbatch_invented01"),
                ("GET", base + "/msgbatch_invented01/results"),
                ("POST", base + "/msgbatch_invented01/cancel"),
                ("GET", base + "?limit=100"),
            ],
        )

    def test_cancel_reads_the_state_from_the_response(self) -> None:
        cases = [
            ("canceling", {"processing": 3}, BATCH_RUNNING),
            ("ended", {"succeeded": 1, "canceled": 2}, BATCH_CANCELLED),
            # A cancel does not always give cancelled requests.
            ("ended", {"succeeded": 3}, BATCH_COMPLETED),
        ]
        for processing_status, counts, state in cases:
            with self.subTest(processing_status=processing_status, counts=counts):
                provider, transport = self._provider(_batch(processing_status, **counts))
                status = provider.cancel_batch("msgbatch_invented01")
                self.assertEqual(status.state, state)
                self.assertEqual(status.total, 3)
                self.assertEqual(len(transport.calls), 1)

    def test_results_matched_by_request_id(self) -> None:
        provider, _ = self._provider(_ok(_fixture("results.jsonl")))
        results = provider.batch_results("msgbatch_invented01")
        by_id = {result.request_id: result for result in results}
        self.assertEqual(len(by_id), len(results))
        # The fixture has the lines in a different order from the requests.
        self.assertEqual([result.request_id for result in results][0], "req-c")
        self.assertEqual(by_id["req-a"].status, RESULT_SUCCEEDED)
        self.assertEqual(json.loads(by_id["req-a"].text), {"answer": "for a"})
        self.assertEqual((by_id["req-a"].input_tokens, by_id["req-a"].output_tokens), (11, 7))

    def test_duplicate_result_identifier_is_an_error(self) -> None:
        line = b'{"custom_id": "req-a", "result": {"type": "expired"}}\n'
        provider, _ = self._provider(_ok(line + line))
        with self.assertRaises(ProviderError):
            provider.batch_results("msgbatch_invented01")

    def test_error_and_expired_items_mapped(self) -> None:
        provider, _ = self._provider(_ok(_fixture("results.jsonl")))
        by_id = {r.request_id: r for r in provider.batch_results("msgbatch_invented01")}
        self.assertEqual(sorted(by_id), ["req-a", "req-b", "req-c", "req-d", "req-e", "req-f"])
        self.assertEqual(by_id["req-b"].status, RESULT_FAILED)
        self.assertIn("invalid_request_error", by_id["req-b"].error)
        self.assertIn("Invented validation message.", by_id["req-b"].error)
        self.assertFalse(by_id["req-b"].retryable)
        self.assertEqual(by_id["req-e"].status, RESULT_FAILED)
        self.assertTrue(by_id["req-e"].retryable)
        self.assertEqual(by_id["req-c"].status, RESULT_EXPIRED)
        self.assertEqual(by_id["req-d"].status, RESULT_CANCELLED)
        for request_id in ("req-b", "req-c", "req-d", "req-e"):
            self.assertEqual(by_id[request_id].text, "")
            self.assertFalse(by_id[request_id].ok)
        # A success item with the stop reason `max_tokens` is not a good result.
        self.assertEqual(by_id["req-f"].status, RESULT_FAILED)
        self.assertIn("max_tokens", by_id["req-f"].error)

    def test_states_mapped(self) -> None:
        cases = [
            ("in_progress", {"processing": 3}, BATCH_RUNNING, False),
            ("in_progress", {"processing": 1, "succeeded": 2}, BATCH_RUNNING, False),
            ("canceling", {"processing": 2, "succeeded": 1}, BATCH_RUNNING, False),
            ("ended", {"succeeded": 3}, BATCH_COMPLETED, True),
            ("ended", {"succeeded": 2, "errored": 1}, BATCH_COMPLETED, True),
            ("ended", {"errored": 3}, BATCH_FAILED, True),
            ("ended", {"succeeded": 1, "expired": 2}, BATCH_EXPIRED, True),
            ("ended", {"succeeded": 1, "canceled": 2}, BATCH_CANCELLED, True),
        ]
        for processing_status, counts, state, final in cases:
            with self.subTest(processing_status=processing_status, counts=counts):
                provider, _ = self._provider(_batch(processing_status, **counts))
                status = provider.batch_status("msgbatch_invented01")
                self.assertEqual(status.batch_id, "msgbatch_invented01")
                self.assertEqual(status.state, state)
                self.assertEqual(status.final, final)
                self.assertEqual(status.total, 3)
                self.assertEqual(status.pending, counts.get("processing", 0))
                self.assertEqual(status.succeeded, counts.get("succeeded", 0))
                self.assertEqual(status.failed, counts.get("errored", 0))
                self.assertEqual(status.expired, counts.get("expired", 0))
                self.assertEqual(status.cancelled, counts.get("canceled", 0))
        provider, _ = self._provider(_batch("invented_status"))
        with self.assertRaises(ProviderError):
            provider.batch_status("msgbatch_invented01")

    def test_ambiguous_submit_raises(self) -> None:
        lost = [
            TransportError("POST https://api.anthropic.com/v1/messages/batches failed: TimeoutError"),
            TransportError("POST https://api.anthropic.com/v1/messages/batches failed: ConnectionResetError"),
            HttpResponse(504, {}, b""),
            HttpResponse(500, {}, b""),
            _ok(b"not json"),
        ]
        for response in lost:
            with self.subTest(response=repr(response)):
                provider, transport = self._provider(response)
                with self.assertRaises(AmbiguousSubmitError) as caught:
                    provider.submit_batch([_request()], "label")
                self.assertFalse(caught.exception.retryable)
                # The provider does not submit again by itself.
                self.assertEqual(len(transport.calls), 1)
        # A clear refusal is not ambiguous: the provider did not store the batch.
        provider, _ = self._provider(HttpResponse(400, {}, _fixture("error.json")))
        with self.assertRaises(ProviderError) as caught:
            provider.submit_batch([_request()], "label")
        self.assertNotIsInstance(caught.exception, AmbiguousSubmitError)
        self.assertFalse(caught.exception.retryable)

    def test_find_batch_after_lost_response(self) -> None:
        # The submit loses its response. The server stored the batch.
        provider, transport = self._provider(
            TransportError("POST https://api.anthropic.com/v1/messages/batches failed: TimeoutError"),
            _ok(_fixture("batch_list.json")),
        )
        requests = [_request("req-a"), _request("req-b"), _request("req-c")]
        submitted_after = _epoch(CREATED_NEW) - 30.0
        with self.assertRaises(AmbiguousSubmitError):
            provider.submit_batch(requests, "run-1-extract")
        lookup = provider.find_batch("run-1-extract", submitted_after, len(requests))
        self.assertEqual(lookup.outcome, LOOKUP_FOUND)
        self.assertEqual(lookup.batch_id, "msgbatch_invented01")
        # One submit and one list call. The provider did not submit again.
        self.assertEqual(
            [(call["method"], call["url"]) for call in transport.calls],
            [
                ("POST", "https://api.anthropic.com/v1/messages/batches"),
                ("GET", "https://api.anthropic.com/v1/messages/batches?limit=100"),
            ],
        )
        self.assertIsNone(transport.calls[1]["body"])
        self.assertEqual(transport.calls[1]["headers"]["x-api-key"], self.key)
        self.assertEqual(transport.calls[1]["headers"]["anthropic-version"], API_VERSION)
        # A batch that was created exactly at the submit time is a candidate.
        provider, _ = self._provider(_ok(_fixture("batch_list.json")))
        lookup = provider.find_batch("run-1-extract", _epoch(CREATED_NEW), 3)
        self.assertEqual(lookup, BatchLookup.found("msgbatch_invented01"))

    def test_find_batch_none_when_no_batch_is_new(self) -> None:
        # The server did not store the batch: all batches are older than the submit.
        provider, transport = self._provider(_ok(_fixture("batch_list.json")))
        lookup = provider.find_batch("label", _epoch(CREATED_NEW) + 1.0, 3)
        self.assertEqual(lookup.outcome, LOOKUP_NONE)
        self.assertEqual(lookup.batch_id, "")
        self.assertEqual(len(transport.calls), 1)
        # An empty list also gives `none`.
        provider, _ = self._provider(_list_page([]))
        self.assertEqual(provider.find_batch("label", 0.0, 3).outcome, LOOKUP_NONE)

    def test_find_batch_uncertain_cases(self) -> None:
        new = _epoch(CREATED_NEW)
        both = json.loads(_fixture("batch_list.json"))["data"]
        no_id = copy.deepcopy(both[0])
        del no_id["id"]
        bad_time = copy.deepcopy(both[0])
        bad_time["created_at"] = "invented text"
        no_zone = copy.deepcopy(both[0])
        no_zone["created_at"] = "2026-11-20T18:37:24"
        cases = [
            # The request count is different.
            ("count", _ok(_fixture("batch_list.json")), new - 30.0, 4),
            # Two batches are at or after the submit time.
            ("two", _ok(_fixture("batch_list.json")), _epoch(CREATED_OLD) - 30.0, 3),
            ("no id", _list_page([no_id]), new - 30.0, 3),
            ("bad time", _list_page([bad_time]), new - 30.0, 3),
            ("no zone", _list_page([no_zone]), new - 30.0, 3),
            ("not a batch", _list_page(["text"]), new - 30.0, 3),
            ("no data", _ok(b'{"has_more": false}'), new - 30.0, 3),
            ("no has_more", _ok(json.dumps({"data": [both[0]]}).encode("utf-8")), new - 30.0, 3),
            ("no last_id", _list_page([both[0]], has_more=True, last_id=None), new - 30.0, 3),
        ]
        for name, response, submitted_after, count in cases:
            with self.subTest(case=name):
                provider, _ = self._provider(response)
                lookup = provider.find_batch("label", submitted_after, count)
                self.assertEqual(lookup.outcome, LOOKUP_UNCERTAIN)
                self.assertEqual(lookup.batch_id, "")

    def test_find_batch_reads_the_next_page(self) -> None:
        both = json.loads(_fixture("batch_list.json"))["data"]
        provider, transport = self._provider(
            _list_page([both[0]], has_more=True, last_id="msgbatch_invented01"),
            _list_page([both[1]]),
        )
        lookup = provider.find_batch("label", _epoch(CREATED_NEW) - 30.0, 3)
        self.assertEqual(lookup, BatchLookup.found("msgbatch_invented01"))
        base = "https://api.anthropic.com/v1/messages/batches"
        self.assertEqual(
            [call["url"] for call in transport.calls],
            [base + "?limit=100", base + "?limit=100&after_id=msgbatch_invented01"],
        )
        # A second new batch on the next page makes the answer uncertain.
        newer = copy.deepcopy(both[0])
        newer["id"] = "msgbatch_invented02"
        provider, _ = self._provider(
            _list_page([newer], has_more=True, last_id="msgbatch_invented02"),
            _list_page(both),
        )
        lookup = provider.find_batch("label", _epoch(CREATED_NEW) - 30.0, 3)
        self.assertEqual(lookup.outcome, LOOKUP_UNCERTAIN)

    def test_find_batch_stops_after_the_page_limit(self) -> None:
        both = json.loads(_fixture("batch_list.json"))["data"]
        page = _list_page([both[0]], has_more=True, last_id="msgbatch_invented01")
        provider, transport = self._provider(*[page] * (MAX_LIST_PAGES + 1))
        lookup = provider.find_batch("label", _epoch(CREATED_NEW) - 30.0, 3)
        self.assertEqual(lookup.outcome, LOOKUP_UNCERTAIN)
        self.assertEqual(len(transport.calls), MAX_LIST_PAGES)

    def test_find_batch_list_failure_is_an_error(self) -> None:
        provider, _ = self._provider(HttpResponse(529, {}, _fixture("error.json")))
        with self.assertRaises(ProviderError) as caught:
            provider.find_batch("label", 0.0, 3)
        self.assertTrue(caught.exception.retryable)
        provider, _ = self._provider(_ok(b"not json"))
        with self.assertRaises(ProviderError):
            provider.find_batch("label", 0.0, 3)

    def test_retryable_only_for_recorded_statuses(self) -> None:
        cases = [
            (400, {}, False),
            (401, {}, False),
            (402, {}, False),
            (403, {}, False),
            (404, {}, False),
            (413, {}, False),
            (408, {}, True),
            (409, {}, True),
            (429, {"retry-after": "2"}, True),
            (429, {}, False),
            (500, {}, True),
            (504, {}, True),
            (529, {}, True),
            (529, {"x-should-retry": "false"}, False),
            (400, {"x-should-retry": "true"}, True),
        ]
        for status, headers, retryable in cases:
            with self.subTest(status=status, headers=headers):
                provider, _ = self._provider(HttpResponse(status, headers, _fixture("error.json")))
                with self.assertRaises(ProviderError) as caught:
                    provider.send(_request())
                self.assertEqual(caught.exception.retryable, retryable)
                self.assertIn(str(status), str(caught.exception))

    def test_key_never_in_error_or_log(self) -> None:
        echo = copy.deepcopy(json.loads(_fixture("error.json")))
        echo["error"]["message"] = "Invented message that repeats the key " + self.key
        echo_body = json.dumps(echo).encode("utf-8")
        leak = TransportError("POST failed with the header " + self.key)
        steps = [
            (lambda p: p.send(_request()), HttpResponse(401, {}, echo_body)),
            (lambda p: p.send(_request()), leak),
            (lambda p: p.submit_batch([_request()], "label"), HttpResponse(401, {}, echo_body)),
            (lambda p: p.submit_batch([_request()], "label"), leak),
            (lambda p: p.batch_status("msgbatch_invented01"), HttpResponse(404, {}, echo_body)),
            (lambda p: p.batch_results("msgbatch_invented01"), HttpResponse(404, {}, echo_body)),
            (lambda p: p.cancel_batch("msgbatch_invented01"), HttpResponse(409, {}, echo_body)),
            (lambda p: p.find_batch("label", 0.0, 1), HttpResponse(401, {}, echo_body)),
            (lambda p: p.find_batch("label", 0.0, 1), leak),
        ]
        messages = []
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("test").debug("marker")
            for action, response in steps:
                provider, transport = self._provider(response)
                with self.assertRaises(ProviderError) as caught:
                    action(provider)
                # The key went to the transport in the header only.
                self.assertEqual(transport.calls[0]["headers"]["x-api-key"], self.key)
                self.assertNotIn(self.key.encode("utf-8"), transport.calls[0]["body"] or b"")
                messages.append(str(caught.exception))
                messages.append(repr(caught.exception))
        self.assertEqual(len(messages), 2 * len(steps))
        for message in messages:
            self.assertNotIn(self.key, message)
        self.assertIn("<redacted>", messages[0])
        self.assertEqual([record.getMessage() for record in logs.records], ["marker"])
        self.assertNotIn(self.key, repr(provider))
        self.assertNotIn(self.key, repr(vars(provider)).replace(repr(self.environ), ""))

    def test_missing_key_is_clear_error(self) -> None:
        actions = [
            lambda p: p.send(_request()),
            lambda p: p.submit_batch([_request()], "label"),
            lambda p: p.batch_status("msgbatch_invented01"),
            lambda p: p.batch_results("msgbatch_invented01"),
            lambda p: p.cancel_batch("msgbatch_invented01"),
            lambda p: p.find_batch("label", 0.0, 1),
        ]
        for environ in ({}, {KEY_VARIABLE: ""}, {KEY_VARIABLE: "   "}):
            for action in actions:
                transport = FakeTransport()
                provider = AnthropicProvider(transport, environ=environ)
                with self.assertRaises(UsageError) as caught:
                    action(provider)
                self.assertIn("ANTHROPIC_API_KEY", str(caught.exception))
                self.assertEqual(transport.calls, [])

    def test_capabilities(self) -> None:
        provider, transport = self._provider()
        for model in ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"):
            capabilities = provider.capabilities(model)
            self.assertTrue(capabilities.batch)
            self.assertTrue(capabilities.structured_output)
        with self.assertRaises(UsageError):
            provider.capabilities("invented-model")
        with self.assertRaises(UsageError):
            provider.send(
                ModelRequest("req-a", "invented-model", "system", "user", None, 16)
            )
        self.assertEqual(transport.calls, [])

    def test_batch_identifier_is_checked(self) -> None:
        provider, transport = self._provider()
        for batch_id in ("", "../messages", "a/b", "a?b=c"):
            with self.assertRaises(ProviderError):
                provider.batch_status(batch_id)
        self.assertEqual(transport.calls, [])


if __name__ == "__main__":
    unittest.main()
