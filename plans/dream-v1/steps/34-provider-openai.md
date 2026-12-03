---
id: 34-provider-openai
status: done
depends_on: [02-research-providers, 31-provider-base]
touches:
  - src/dream/providers/openai.py
  - tests/test_dream_provider_openai.py
  - tests/fixtures/provider_openai/**
  - plans/dream-v1/steps/34-provider-openai.md
lane: none
gate: bash scripts/gate.sh test_dream_provider_openai.OpenAIProviderTests.test_standard_request_shape test_dream_provider_openai.OpenAIProviderTests.test_batch_submit_shape test_dream_provider_openai.OpenAIProviderTests.test_results_matched_by_request_id test_dream_provider_openai.OpenAIProviderTests.test_error_and_expired_items_mapped test_dream_provider_openai.OpenAIProviderTests.test_states_mapped test_dream_provider_openai.OpenAIProviderTests.test_ambiguous_submit_raises test_dream_provider_openai.OpenAIProviderTests.test_find_batch_after_lost_response test_dream_provider_openai.OpenAIProviderTests.test_key_never_in_error_or_log test_dream_provider_openai.OpenAIProviderTests.test_missing_key_is_clear_error
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step printed 'gate ok'. 396 tests ran (2 skipped), and each of the 9 named tests passed."
---

# Implement the OpenAI provider

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- Read the section `## OpenAI` of `docs/research/providers.md` first. Use the endpoints, headers, request formats and states from the record. If the record does not have a fact that you need, set the step to `blocked` and name the fact. Do not use a fact from memory.
- `src/dream/providers/openai.py`: class that implements `Provider` with the injected `HttpTransport`. Use the official REST API directly. Do not import a vendor SDK.
- Read the API key from the environment variable that the record names. A missing key raises `UsageError` with the name of the variable. The key never appears in an error message, a log line or a stored artifact.
- `send` makes one standard request with structured output for the given schema. `submit_batch` uses only the batch endpoints. Put `request_id` in the custom identifier field. Implement `find_batch` with the method that the "Idempotency" item of the record gives for this provider.
- Map each provider state to a `BatchStatus.state`, and each result item to a `ModelResult`. Match results by the custom identifier, never by position.
- A timeout or a connection loss during a submit raises `AmbiguousSubmitError`. Mark an error `retryable` only for the status codes that the record lists as safe to retry.
- `capabilities(model)` reports batch support and structured output support from a table in the module that comes from the record. An unknown model raises `UsageError`.
- Tests use a fake transport with response bodies in `tests/fixtures/provider_openai/`. Write the bodies from the shapes in the record, with invented values. No test uses the network.

## Required tests

Write these tests in `tests/test_dream_provider_openai.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_provider_openai.OpenAIProviderTests.test_standard_request_shape`
- `test_dream_provider_openai.OpenAIProviderTests.test_batch_submit_shape`
- `test_dream_provider_openai.OpenAIProviderTests.test_results_matched_by_request_id`
- `test_dream_provider_openai.OpenAIProviderTests.test_error_and_expired_items_mapped`
- `test_dream_provider_openai.OpenAIProviderTests.test_states_mapped`
- `test_dream_provider_openai.OpenAIProviderTests.test_ambiguous_submit_raises`
- `test_dream_provider_openai.OpenAIProviderTests.test_find_batch_after_lost_response`
- `test_dream_provider_openai.OpenAIProviderTests.test_key_never_in_error_or_log`
- `test_dream_provider_openai.OpenAIProviderTests.test_missing_key_is_clear_error`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `02-research-providers`: verify the OpenAI and Anthropic API facts: batch, limits, retention and prices.
- `31-provider-base`: define the provider interface, the HTTP transport and a fake provider.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

Date: 2026-12-03. The step is done. The earlier `blocked` notes are removed, because `docs/research/providers.md` now has the 10 facts (section "OpenAI reference details").

Decisions in the code that the record does not state directly. Step `70-live-smoke` must confirm them against the real API:

- The `file` part of the upload has the content type `application/octet-stream`. The record gives no rule for it.
- The label of the batch is in `metadata` with the key `dream_label`. The name of the output format is `dream_output`.
- A `max_output_tokens` value below 16 is sent as 16, the minimum of the API.
- A batch create that gives a status of 500 or more, or a response with no `id`, raises `AmbiguousSubmitError`. The provider possibly stored the batch.
- A 429 is `retryable` only with the code `slow_down`, or with a message that contains "rate limit" and no code from the "do not retry" list.
- `cancel_batch` reads the batch again after the cancel call. The record does not give the body of the cancel response.
- For a batch in the state `cancelled`, `batch_results` downloads the input file (`input_file_id`) with the file content URL to get the request identifiers. A request with no line in the output file and the error file gets the result `cancelled`. If the download fails, these requests are not in the list.
- `request_counts` has only `total`, `completed` and `failed`. The remainder counts as `pending` while the batch runs, as `expired` or `cancelled` in those final states, and as `failed` in the state `failed`.
- `find_batch` reads all pages and compares only the label. The record gives no order for the list.

