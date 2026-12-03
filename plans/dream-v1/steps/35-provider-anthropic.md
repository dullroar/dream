---
id: 35-provider-anthropic
status: pending
depends_on: [02-research-providers, 31-provider-base]
touches:
  - src/dream/providers/anthropic.py
  - tests/test_dream_provider_anthropic.py
  - tests/fixtures/provider_anthropic/**
  - plans/dream-v1/steps/35-provider-anthropic.md
lane: none
gate: bash scripts/gate.sh test_dream_provider_anthropic.AnthropicProviderTests.test_standard_request_shape test_dream_provider_anthropic.AnthropicProviderTests.test_batch_submit_shape test_dream_provider_anthropic.AnthropicProviderTests.test_results_matched_by_request_id test_dream_provider_anthropic.AnthropicProviderTests.test_error_and_expired_items_mapped test_dream_provider_anthropic.AnthropicProviderTests.test_states_mapped test_dream_provider_anthropic.AnthropicProviderTests.test_ambiguous_submit_raises test_dream_provider_anthropic.AnthropicProviderTests.test_find_batch_after_lost_response test_dream_provider_anthropic.AnthropicProviderTests.test_key_never_in_error_or_log test_dream_provider_anthropic.AnthropicProviderTests.test_missing_key_is_clear_error
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Implement the Anthropic provider

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- Read the section `## Anthropic` of `docs/research/providers.md` first. Use the endpoints, headers, request formats and states from the record. If the record does not have a fact that you need, set the step to `blocked` and name the fact. Do not use a fact from memory.
- `src/dream/providers/anthropic.py`: class that implements `Provider` with the injected `HttpTransport`. Use the official REST API directly. Do not import a vendor SDK.
- Read the API key from the environment variable that the record names. A missing key raises `UsageError` with the name of the variable. The key never appears in an error message, a log line or a stored artifact.
- `send` makes one standard request with structured output for the given schema. `submit_batch` uses only the batch endpoints. Put `request_id` in the custom identifier field. Implement `find_batch` with the method that the "Idempotency" item of the record gives for this provider.
- Map each provider state to a `BatchStatus.state`, and each result item to a `ModelResult`. Match results by the custom identifier, never by position.
- A timeout or a connection loss during a submit raises `AmbiguousSubmitError`. Mark an error `retryable` only for the status codes that the record lists as safe to retry.
- `capabilities(model)` reports batch support and structured output support from a table in the module that comes from the record. An unknown model raises `UsageError`.
- Tests use a fake transport with response bodies in `tests/fixtures/provider_anthropic/`. Write the bodies from the shapes in the record, with invented values. No test uses the network.

## Required tests

Write these tests in `tests/test_dream_provider_anthropic.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_provider_anthropic.AnthropicProviderTests.test_standard_request_shape`
- `test_dream_provider_anthropic.AnthropicProviderTests.test_batch_submit_shape`
- `test_dream_provider_anthropic.AnthropicProviderTests.test_results_matched_by_request_id`
- `test_dream_provider_anthropic.AnthropicProviderTests.test_error_and_expired_items_mapped`
- `test_dream_provider_anthropic.AnthropicProviderTests.test_states_mapped`
- `test_dream_provider_anthropic.AnthropicProviderTests.test_ambiguous_submit_raises`
- `test_dream_provider_anthropic.AnthropicProviderTests.test_find_batch_after_lost_response`
- `test_dream_provider_anthropic.AnthropicProviderTests.test_key_never_in_error_or_log`
- `test_dream_provider_anthropic.AnthropicProviderTests.test_missing_key_is_clear_error`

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

Status on 2026-12-03: **blocked** on missing facts in `docs/research/providers.md`. That file is outside `touches`.

### Missing facts

`find_batch` must list the batches and compare `created_at` (item "Idempotency" of the record). The record does not have these facts:

1. The response body of `GET /v1/messages/batches`: the name of the field that holds the list of batch objects.
2. The pagination of that list: the field that tells if a next page exists, and the value to send as `after_id`.
3. The order of the list (newest first or oldest first). This decides if one page of 20 is sufficient.
4. The format of `created_at` in a batch object (for example an RFC 3339 text or a number), so that the code can compare it with `submitted_after`.

An operator must add these facts to the section `## Anthropic` of the record. Then an agent can finish this step.

A second agent examined the record again on 2026-12-03. The record has no change since the first commit of the repository, so the four facts are still missing. The step stays blocked. A new run of this step cannot finish it until the record changes. `bash scripts/gate.sh test_dream_provider_anthropic` gave `gate ok` again.

### Done

- `src/dream/providers/anthropic.py`: `capabilities`, `send`, `submit_batch`, `batch_status`, `batch_results` and `cancel_batch` are complete, from the record only.
- `find_batch` is a placeholder. It makes no call and returns `BatchLookup.uncertain()`, which is the safe answer.
- `tests/test_dream_provider_anthropic.py` has 8 of the 9 required tests and 8 more tests. All pass. `bash scripts/gate.sh test_dream_provider_anthropic` gave `gate ok`.
- Fixtures are in `tests/fixtures/provider_anthropic/`. `batch.json` has no `created_at` and no `expires_at`, because the record does not give their format.

### Remains

- Implement `find_batch` with the rule of the record: no batch at or after `submitted_after` gives `none`; one such batch whose total of `request_counts` equals `request_count` gives `found`; any other case gives `uncertain`. The provider does not know the state store, so the caller must check that the batch is not known.
- Add a fixture for the batch list and the test `test_find_batch_after_lost_response`. The gate of the step fails until this test exists.
- Then set `status: done` and fill `evidence`.

### Decisions to examine

- `submit_batch` raises `AmbiguousSubmitError` for a transport failure, for the HTTP statuses 408 and 500 or more, and for a 200 answer without a batch identifier. The server possibly stored the batch in these cases.
- `cancel_batch` reads the state with a second call (`GET` of the batch), because the record does not give the response body of the cancel endpoint.
- An `ended` batch maps to `cancelled` if a request was cancelled, else to `expired` if a request expired, else to `failed` if no request succeeded and one or more failed, else to `completed`. `canceling` maps to `running`.
- A result with the stop reason `max_tokens` or `refusal` is a `failed` result that keeps its token counts.
