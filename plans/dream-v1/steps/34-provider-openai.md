---
id: 34-provider-openai
status: pending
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
evidence: ""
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

Date: 2026-12-03. Status: `blocked`. No code was written. Only this file changed.

Second check on 2026-12-03 by another agent: `docs/research/providers.md` did not change after the first check (its only commit is the initial one). The 10 missing facts below are still missing. The step stays `blocked`. Do not start this step again until the record changes.

### Reason

The section `## OpenAI` of `docs/research/providers.md` does not have all the facts that this step needs. The step and the plan do not permit a fact from memory. The record itself says that the OpenAI section has items that are "not checked".

### Missing facts that block the work

An operator must add these facts to `docs/research/providers.md`, with the source URL. Then set this step to `pending` again.

Standard request (`POST /v1/responses`):

1. The name of the body field that sets the limit of output tokens. The record says "not checked". Without it, `send` cannot apply `max_output_tokens`.
2. The names of the usage fields in the response (input tokens and output tokens). The record says "not checked". Without them, `ModelResult` has no token counts for the cost record.
3. The role value (or the body field) that carries the system text. The record gives `input` as a list of `{"role": ..., "content": ...}`, with no role values.
4. The exact shape of the `output` list: the `type` value of the message item, the name of the field that holds the text in an `output_text` part, and the name of the field that holds the text in a `refusal` part.

Batch:

5. `POST /v1/files`: the name of the multipart form part that holds the file, the necessary file name or content type (if any), and the name of the response field that holds the file identifier.
6. The batch object (response of `POST /v1/batches` and `GET /v1/batches/{id}`): the name of the field that holds the batch identifier, the name of the field that holds the state, and the names of the fields that hold the request counts. The record lists the state values, not the field names.
7. The value of `endpoint` in `POST /v1/batches` for the Responses API. The record gives `/v1/responses` only for the `url` of an input line.
8. `GET /v1/batches`: the name of the list field in the response, the signal that more pages exist, and the value to send in `after`. `find_batch` needs these to read all pages.
9. The limits of `metadata` (number of keys, length of a key and of a value). `find_batch` stores the label there.

Capabilities:

10. Batch support and structured-output support for each model (`gpt-5.6-luna`, `gpt-5.6-terra`, `gpt-5.6-sol`). The record says "not checked for each model", and that the model identifiers came from an automatic summary. The capability table must come from the record.

### Facts that are open but do not block

- The status codes that are safe to retry: "not checked". The step permits `retryable` only for listed codes. With an empty list, no HTTP status is `retryable`. This is safe, and it makes the tool stop more frequently than necessary.
- The key variable `OPENAI_API_KEY`: the record names it, with the note "not checked on a documentation page". The name in the record is sufficient for the code.
- The shape of the error body for a status of 400 or more. The code can report the status code only.

### Facts in the record that are sufficient

The URL and the headers of the standard request, `text.format` for structured output, the shape of an input line and of the output and error lines, the names `input_file_id`, `completion_window`, `metadata`, `output_file_id` and `error_file_id`, the file download URL, the cancel URL, the batch states, the code `batch_expired`, and the idempotency method (list the batches and look for the label in `metadata`).

### Plan for the next agent, after the record is complete

- State map: `validating` to `submitted`; `in_progress`, `finalizing` and `cancelling` to `running`; `completed`, `failed`, `expired` and `cancelled` to the states with the same name.
- Result map: a success line with a `completed` body is `succeeded`. An error line with the code `batch_expired` is `expired`. Other error lines are `failed`. Decide the `cancelled` result from the record (item 6).
- Read the output file and the error file. Match each line by `custom_id`.
- A `TransportError` in the file upload or in the batch create raises `AmbiguousSubmitError`.
- `find_batch` gives `found` for one batch with the label, `none` for no batch, and `uncertain` for two or more.
- Put the key only in the `Authorization` header. Do not put a header value or a response header in an error message.
