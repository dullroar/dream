"""Tests of the provider interface, the HTTP transport and the fake provider."""
from __future__ import annotations

import io
import unittest
import urllib.error
from email.message import Message

from dream.errors import DreamError, UsageError
from dream.providers.base import (
    AmbiguousSubmitError,
    BatchLookup,
    BatchStatus,
    ModelRequest,
    ModelResult,
    Provider,
    ProviderError,
)
from dream.providers.fake import BATCH_METHODS, FakeProvider
from dream.providers.http import HttpResponse, HttpTransport, TransportError


def make_request(request_id: str, user: str = "text") -> ModelRequest:
    return ModelRequest(
        request_id=request_id,
        model="fake-model",
        system="You are a test.",
        user=user,
        schema={"type": "object"},
        max_output_tokens=100,
    )


def echo(request: ModelRequest) -> str:
    return "answer for " + request.request_id


def make_requests(count: int) -> list[ModelRequest]:
    return [make_request("req-%d" % (index,)) for index in range(count)]


class FakeProviderTests(unittest.TestCase):
    def test_sync_request(self):
        provider = FakeProvider(echo)
        result = provider.send(make_request("req-1", user="some user text"))
        self.assertIsInstance(provider, Provider)
        self.assertEqual(result.request_id, "req-1")
        self.assertEqual(result.status, "succeeded")
        self.assertTrue(result.ok)
        self.assertEqual(result.text, "answer for req-1")
        self.assertGreater(result.input_tokens, 0)
        self.assertGreater(result.output_tokens, 0)
        self.assertEqual(result.error, "")

    def test_sync_request_can_fail(self):
        provider = FakeProvider(echo)
        provider.fail_requests = {"req-1"}
        result = provider.send(make_request("req-1"))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.text, "")
        self.assertNotEqual(result.error, "")

    def test_responder_error_becomes_failed_result(self):
        def responder(request):
            raise ProviderError("too many requests", retryable=True)

        result = FakeProvider(responder).send(make_request("req-1"))
        self.assertEqual(result.status, "failed")
        self.assertTrue(result.retryable)
        self.assertIn("too many requests", result.error)

    def test_batch_results_out_of_order(self):
        provider = FakeProvider(echo)
        provider.reverse_results = True
        requests = make_requests(4)
        batch_id = provider.submit_batch(requests, "label-1")
        self.assertEqual(provider.batch_status(batch_id).state, "completed")
        results = provider.batch_results(batch_id)
        self.assertEqual(
            [result.request_id for result in results], ["req-3", "req-2", "req-1", "req-0"]
        )
        # Each result still belongs to its request.
        for result in results:
            self.assertEqual(result.text, "answer for " + result.request_id)

    def test_batch_partial_and_expired(self):
        provider = FakeProvider(echo)
        provider.unfinished = {"req-1", "req-3"}
        provider.fail_requests = {"req-2"}
        batch_id = provider.submit_batch(make_requests(4), "label-1")

        status = provider.batch_status(batch_id)
        self.assertEqual(status.state, "running")
        self.assertFalse(status.final)
        self.assertEqual((status.total, status.pending), (4, 2))
        self.assertEqual((status.succeeded, status.failed), (1, 1))
        partial = {result.request_id: result.status for result in provider.batch_results(batch_id)}
        self.assertEqual(partial, {"req-0": "succeeded", "req-2": "failed"})

        provider.expire = True
        status = provider.batch_status(batch_id)
        self.assertEqual(status.state, "expired")
        self.assertTrue(status.final)
        self.assertEqual((status.pending, status.expired), (0, 2))
        final = {result.request_id: result for result in provider.batch_results(batch_id)}
        self.assertEqual(
            {key: value.status for key, value in final.items()},
            {"req-0": "succeeded", "req-1": "expired", "req-2": "failed", "req-3": "expired"},
        )
        self.assertEqual(final["req-1"].text, "")
        self.assertEqual(final["req-0"].text, "answer for req-0")

        # An expired batch stays expired when the requests are released later.
        provider.expire = False
        provider.finish()
        self.assertEqual(provider.batch_status(batch_id).state, "expired")

    def test_unfinished_requests_complete_after_finish(self):
        provider = FakeProvider(echo)
        provider.hold_all = True
        batch_id = provider.submit_batch(make_requests(2), "label-1")
        self.assertEqual(provider.batch_status(batch_id).state, "running")
        self.assertEqual(provider.batch_results(batch_id), [])
        provider.finish()
        status = provider.batch_status(batch_id)
        self.assertEqual((status.state, status.succeeded), ("completed", 2))

    def test_ambiguous_submit_then_found(self):
        provider = FakeProvider(echo, clock=lambda: 1000.0)
        provider.ambiguous_submit = True
        requests = make_requests(3)
        with self.assertRaises(AmbiguousSubmitError) as caught:
            provider.submit_batch(requests, "run-1-extract")
        self.assertIsInstance(caught.exception, ProviderError)
        self.assertIsInstance(caught.exception, DreamError)

        lookup = provider.find_batch("run-1-extract", 999.0, 3)
        self.assertEqual(lookup.outcome, "found")
        self.assertEqual(lookup.batch_id, provider.batch_ids[0])
        # The found batch is usable. A second submit is not necessary.
        self.assertEqual(len(provider.batch_results(lookup.batch_id)), 3)
        self.assertEqual(provider.calls["submit_batch"], 1)
        self.assertEqual(provider.find_batch("another-label", 999.0, 3), BatchLookup.none())

    def test_ambiguous_submit_not_stored_gives_none(self):
        provider = FakeProvider(echo)
        provider.ambiguous_submit = True
        provider.store_on_ambiguous = False
        with self.assertRaises(AmbiguousSubmitError):
            provider.submit_batch(make_requests(2), "label-1")
        self.assertEqual(provider.find_batch("label-1", 0.0, 2).outcome, "none")
        # The failure occurs one time only. The new submit is safe.
        batch_id = provider.submit_batch(make_requests(2), "label-1")
        self.assertEqual(provider.find_batch("label-1", 0.0, 2), BatchLookup.found(batch_id))

    def test_find_batch_without_label_support(self):
        now = [1000.0]
        provider = FakeProvider(echo, clock=lambda: now[0])
        provider.supports_label = False
        old = provider.submit_batch(make_requests(2), "old")
        now[0] = 2000.0
        self.assertEqual(provider.find_batch("new", 1500.0, 2).outcome, "none")
        first = provider.submit_batch(make_requests(2), "new")
        self.assertNotEqual(first, old)
        self.assertEqual(provider.find_batch("new", 1500.0, 2), BatchLookup.found(first))
        self.assertEqual(provider.find_batch("new", 1500.0, 5).outcome, "none")
        provider.submit_batch(make_requests(2), "new")
        lookup = provider.find_batch("new", 1500.0, 2)
        self.assertEqual(lookup.outcome, "uncertain")
        self.assertEqual(lookup.batch_id, "")

    def test_calls_are_counted_by_kind(self):
        provider = FakeProvider(echo)
        self.assertEqual(set(provider.calls.values()), {0})
        batch_id = provider.submit_batch(make_requests(2), "label-1")
        provider.find_batch("label-1", 0.0, 2)
        provider.batch_status(batch_id)
        provider.batch_status(batch_id)
        provider.batch_results(batch_id)
        provider.cancel_batch(batch_id)
        self.assertEqual(provider.calls["submit_batch"], 1)
        self.assertEqual(provider.calls["find_batch"], 1)
        self.assertEqual(provider.calls["batch_status"], 2)
        self.assertEqual(provider.calls["batch_results"], 1)
        self.assertEqual(provider.calls["cancel_batch"], 1)
        self.assertEqual(provider.batch_calls, 6)
        # No standard request was made.
        self.assertEqual(provider.calls["send"], 0)
        self.assertEqual(provider.standard_calls, 0)

        other = FakeProvider(echo)
        other.send(make_request("req-1"))
        other.send(make_request("req-2"))
        other.capabilities("fake-model")
        self.assertEqual(other.calls["send"], 2)
        self.assertEqual(other.standard_calls, 2)
        self.assertEqual(other.calls["capabilities"], 1)
        self.assertEqual(other.batch_calls, 0)
        for method in BATCH_METHODS:
            self.assertEqual(other.calls[method], 0)

    def test_cancel(self):
        provider = FakeProvider(echo)
        provider.unfinished = {"req-1", "req-2"}
        batch_id = provider.submit_batch(make_requests(3), "label-1")
        status = provider.cancel_batch(batch_id)
        self.assertIsInstance(status, BatchStatus)
        self.assertEqual(status.state, "cancelled")
        self.assertTrue(status.final)
        self.assertEqual((status.succeeded, status.cancelled, status.pending), (1, 2, 0))
        results = {result.request_id: result.status for result in provider.batch_results(batch_id)}
        self.assertEqual(
            results, {"req-0": "succeeded", "req-1": "cancelled", "req-2": "cancelled"}
        )
        # A cancelled batch stays cancelled.
        provider.finish()
        self.assertEqual(provider.batch_status(batch_id).state, "cancelled")

    def test_cancel_of_completed_batch_changes_nothing(self):
        provider = FakeProvider(echo)
        batch_id = provider.submit_batch(make_requests(2), "label-1")
        status = provider.cancel_batch(batch_id)
        self.assertEqual((status.state, status.succeeded, status.cancelled), ("completed", 2, 0))

    def test_unknown_batch_and_bad_batch(self):
        provider = FakeProvider(echo)
        with self.assertRaises(ProviderError):
            provider.batch_status("no-such-batch")
        with self.assertRaises(ProviderError):
            provider.submit_batch([], "label-1")
        with self.assertRaises(ProviderError):
            provider.submit_batch([make_request("same"), make_request("same")], "label-1")
        self.assertEqual(provider.batch_ids, [])

    def test_capabilities(self):
        provider = FakeProvider(echo, unknown_models=["no-model"])
        capabilities = provider.capabilities("fake-model")
        self.assertTrue(capabilities.batch)
        self.assertTrue(capabilities.structured_output)
        with self.assertRaises(UsageError):
            provider.capabilities("no-model")


class BaseTypeTests(unittest.TestCase):
    def test_request_id_form(self):
        for bad in ("", "has space", "x" * 65, "dot.dot"):
            with self.assertRaises(ValueError):
                make_request(bad)
        self.assertEqual(make_request("a_B-9" + "x" * 59).model, "fake-model")

    def test_unknown_values_are_rejected(self):
        with self.assertRaises(ValueError):
            ModelResult("req-1", "done")
        with self.assertRaises(ValueError):
            BatchStatus("batch-1", "done")
        with self.assertRaises(ValueError):
            BatchLookup("maybe")
        with self.assertRaises(ValueError):
            BatchLookup("found")
        with self.assertRaises(ValueError):
            BatchLookup("none", "batch-1")

    def test_errors(self):
        self.assertFalse(ProviderError("x").retryable)
        self.assertTrue(ProviderError("x", retryable=True).retryable)
        self.assertFalse(AmbiguousSubmitError("x").retryable)

    def test_provider_is_abstract(self):
        with self.assertRaises(TypeError):
            Provider()


class _FakeResponse:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = Message()
        for key, value in headers.items():
            self.headers[key] = value
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeOpener:
    """An opener that records the request and gives a prepared answer."""

    def __init__(self, answer):
        self.answer = answer
        self.requests = []
        self.timeouts = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        self.timeouts.append(timeout)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class HttpTransportTests(unittest.TestCase):
    def setUp(self):
        # Build the value at run time. No tracked file holds a secret-like string.
        self.secret = "-".join(["sk", "test", "value", "0123456789"])
        self.headers = {"Authorization": "Bearer " + self.secret, "Content-Type": "application/json"}

    def test_request_is_sent_and_response_returned(self):
        opener = _FakeOpener(_FakeResponse(200, {"Content-Type": "application/json"}, b'{"ok": true}'))
        transport = HttpTransport(opener=opener)
        response = transport.request("post", "https://api.example.test/v1/x", self.headers, b"{}", 12.5)
        self.assertEqual(response, HttpResponse(200, {"content-type": "application/json"}, b'{"ok": true}'))
        sent = opener.requests[0]
        self.assertEqual(sent.get_method(), "POST")
        self.assertEqual(sent.full_url, "https://api.example.test/v1/x")
        self.assertEqual(sent.data, b"{}")
        self.assertEqual(sent.get_header("Authorization"), "Bearer " + self.secret)
        self.assertEqual(opener.timeouts, [12.5])

    def test_http_error_status_is_a_response(self):
        error = urllib.error.HTTPError(
            "https://api.example.test/v1/x", 429, "Too Many", Message(), io.BytesIO(b"slow down")
        )
        error.headers["Retry-After"] = "3"
        transport = HttpTransport(opener=_FakeOpener(error))
        response = transport.request("GET", "https://api.example.test/v1/x", self.headers, None, 5)
        self.assertEqual(response.status, 429)
        self.assertEqual(response.headers["retry-after"], "3")
        self.assertEqual(response.body, b"slow down")

    def test_connection_failure_has_no_header_value_and_no_query(self):
        for failure in (urllib.error.URLError(ConnectionResetError("reset")), TimeoutError("slow")):
            transport = HttpTransport(opener=_FakeOpener(failure))
            with self.assertLogs(level="DEBUG") as logs:
                import logging

                logging.getLogger("test").debug("marker")
                with self.assertRaises(TransportError) as caught:
                    transport.request(
                        "GET", "https://api.example.test/v1/x?key=" + self.secret, self.headers, None, 5
                    )
            message = str(caught.exception)
            self.assertTrue(caught.exception.retryable)
            self.assertIn("https://api.example.test/v1/x", message)
            self.assertNotIn(self.secret, message)
            self.assertNotIn(self.secret, repr(caught.exception.__dict__))
            self.assertIsNone(caught.exception.__cause__)
            # The transport wrote no log record.
            self.assertEqual([record.getMessage() for record in logs.records], ["marker"])

    def test_only_https_is_accepted(self):
        opener = _FakeOpener(_FakeResponse(200, {}, b""))
        transport = HttpTransport(opener=opener)
        for url in ("http://api.example.test/x", "file:///etc/hostname", "ftp://example.test/x"):
            with self.assertRaises(ProviderError):
                transport.request("GET", url, self.headers, None, 5)
        self.assertEqual(opener.requests, [])


if __name__ == "__main__":
    unittest.main()
