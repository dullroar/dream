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

(none)
