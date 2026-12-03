---
id: 31-provider-base
status: done
depends_on: []
touches:
  - src/dream/providers/base.py
  - src/dream/providers/http.py
  - src/dream/providers/fake.py
  - tests/test_dream_provider_fake.py
  - plans/dream-v1/steps/31-provider-base.md
lane: none
gate: bash scripts/gate.sh test_dream_provider_fake.FakeProviderTests.test_sync_request test_dream_provider_fake.FakeProviderTests.test_batch_results_out_of_order test_dream_provider_fake.FakeProviderTests.test_batch_partial_and_expired test_dream_provider_fake.FakeProviderTests.test_ambiguous_submit_then_found test_dream_provider_fake.FakeProviderTests.test_calls_are_counted_by_kind test_dream_provider_fake.FakeProviderTests.test_cancel
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step printed 'gate ok'. 322 tests ran, 2 skipped, 0 failed. The 6 named tests passed."
---

# Define the provider interface, the HTTP transport and a fake provider

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/providers/base.py`: dataclasses `ModelRequest` (`request_id`, `model`, `system`, `user`, `schema`, `max_output_tokens`), `ModelResult` (`request_id`, `status` of `succeeded`, `failed`, `expired` or `cancelled`, `text`, `input_tokens`, `output_tokens`, `error`, `retryable`) and `BatchStatus` (`batch_id`, `state` of `submitted`, `running`, `completed`, `failed`, `expired` or `cancelled`, counts).
- Abstract class `Provider` with: `name`, `capabilities(model)`, `send(request)` for one standard request, `submit_batch(requests, label)` that returns a batch identifier, `find_batch(label, submitted_after, request_count)` for recovery after an unclear failure, `batch_status(batch_id)`, `batch_results(batch_id)` (a list in any order), `cancel_batch(batch_id)`. The label is deterministic. A provider that can store a label on a batch finds the batch by the label. A provider that cannot (see "Idempotency" in `docs/research/providers.md`) uses the submit time and the request count. `find_batch` returns one of three answers: a batch identifier, `none` (a new submit is safe) or `uncertain` (the tool must stop and ask the user).
- Error classes: `ProviderError` with `retryable`, and `AmbiguousSubmitError` (the request was sent and the result is not known).
- `src/dream/providers/http.py`: class `HttpTransport` with one method `request(method, url, headers, body, timeout)` that uses `urllib.request`. It never logs a header value. Provider classes take the transport as a constructor argument, so that tests inject a fake transport.
- `src/dream/providers/fake.py`: class `FakeProvider` for tests and for the demonstration. It takes a function that maps a request to a result text. It can be set to: return batch results in a different order, leave some requests unfinished, expire a batch, fail a submit with `AmbiguousSubmitError` after it stored the batch, and fail a chosen request. It counts the calls of each method in `calls`, so that a test can prove `no standard request was made`.

## Required tests

Write these tests in `tests/test_dream_provider_fake.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_provider_fake.FakeProviderTests.test_sync_request`
- `test_dream_provider_fake.FakeProviderTests.test_batch_results_out_of_order`
- `test_dream_provider_fake.FakeProviderTests.test_batch_partial_and_expired`
- `test_dream_provider_fake.FakeProviderTests.test_ambiguous_submit_then_found`
- `test_dream_provider_fake.FakeProviderTests.test_calls_are_counted_by_kind`
- `test_dream_provider_fake.FakeProviderTests.test_cancel`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- The repository skeleton: `src/dream/errors.py`, `src/dream/userdirs.py`, `src/dream/adapters/__init__.py`, `scripts/gate.sh`.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
