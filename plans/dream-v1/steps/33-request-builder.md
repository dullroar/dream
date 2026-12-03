---
id: 33-request-builder
status: done
depends_on: [29-prepare, 30-contracts, 31-provider-base]
touches:
  - src/dream/request_builder.py
  - tests/test_dream_requests.py
  - plans/dream-v1/steps/33-request-builder.md
lane: none
gate: bash scripts/gate.sh test_dream_requests.RequestBuilderTests.test_request_id_is_deterministic test_dream_requests.RequestBuilderTests.test_same_requests_in_both_modes test_dream_requests.RequestBuilderTests.test_evidence_is_delimited test_dream_requests.RequestBuilderTests.test_delimiter_in_content_is_neutralized test_dream_requests.RequestBuilderTests.test_request_within_limits
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step passed (375 tests OK, 2 skipped; the 5 named tests OK; context checks ok; secret guard 0 findings; 'gate ok')."
---

# Build the model requests from chunks, the same for both modes

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/request_builder.py`: functions `extract_requests(chunks, model, config)`, `consolidate_requests(candidates, memory_records, decisions, model, config)` and `critique_requests(actions, model, config)`. Each returns a list of `ModelRequest`.
- The functions have no argument for the mode. The batch mode and the immediate mode call the same functions and get equal requests.
- `request_id` is the phase name plus the first 24 hexadecimal characters of a SHA-256 over the contract version, the model and the chunk identifier. A provider can limit the length and the characters of a custom identifier: keep to letters, digits, `-` and `_`, and to 64 characters.
- Put each record between delimiters that carry its evidence identifier. If the content of a record contains the delimiter text, change it so that the content cannot close the block. Test this.
- For consolidation, include only the shared memory records and the earlier decisions that share a target path or an evidence identifier with the candidates. Do not put every file in every request.
- Raise `DreamError` when a request is larger than the configured input limit. Do not truncate silently.

## Required tests

Write these tests in `tests/test_dream_requests.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_requests.RequestBuilderTests.test_request_id_is_deterministic`
- `test_dream_requests.RequestBuilderTests.test_same_requests_in_both_modes`
- `test_dream_requests.RequestBuilderTests.test_evidence_is_delimited`
- `test_dream_requests.RequestBuilderTests.test_delimiter_in_content_is_neutralized`
- `test_dream_requests.RequestBuilderTests.test_request_within_limits`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `29-prepare`: normalize, deduplicate, redact and chunk the records.
- `30-contracts`: write the versioned prompts and the output schemas.
- `31-provider-base`: define the provider interface, the HTTP transport and a fake provider.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- `consolidate_requests` takes one group of candidates and returns one request. The caller (step 37) makes the groups and calls the function one time for each group. A candidate is one observation of the extract phase. It can have the optional keys `target`, `new_target` and `targets`.
- `critique_requests` puts all actions in one request, because a finding gives the position of an action. It has an optional keyword argument `evidence` for the records that the actions name.
- A record of `earlier_dreams` has only hashes in its content. Thus a decision is related to a candidate only when its content or its locator contains a target path or an evidence identifier. A later step that wants related decisions in the request must give decision records with that data.
- The request builder changes `<<<` in all content to `<<` plus the character U+2039. The length of the text does not change.
