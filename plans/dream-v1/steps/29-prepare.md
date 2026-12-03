---
id: 29-prepare
status: done
depends_on: [15-records, 17-redaction]
touches:
  - src/dream/prepare.py
  - tests/test_dream_prepare.py
  - plans/dream-v1/steps/29-prepare.md
lane: none
gate: bash scripts/gate.sh test_dream_prepare.PrepareTests.test_duplicates_removed test_dream_prepare.PrepareTests.test_chunks_are_deterministic test_dream_prepare.PrepareTests.test_chunk_respects_budget test_dream_prepare.PrepareTests.test_redaction_before_chunking test_dream_prepare.PrepareTests.test_oversized_record_split test_dream_prepare.PrepareTests.test_exclusions_reported_without_values
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step passed (289 tests, 2 skipped, the 6 named tests, context checks and secret guard: gate ok)."
---

# Normalize, deduplicate, redact and chunk the records

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/prepare.py`: function `prepare(records, config)` returns `(chunks, report)`.
- Order of work: drop exact duplicates by `content_hash` (keep the record with the strongest trust, and keep the evidence identifiers of the dropped records in an `also_seen_in` list); apply `redact.classify`; group by source; split into chunks.
- Estimate tokens as the number of characters divided by 3, rounded up. This estimate is conservative. Put the function in one place so that a later step can replace it.
- A chunk holds whole records up to `max_input_tokens` minus the allowance for the prompt. Split a record that is larger than one chunk at line boundaries, and set `start` and `end` for each part.
- The result is deterministic: sort the records by `source`, `locator` and `start` before chunking. A chunk identifier is the SHA-256 of its evidence identifiers.
- The report has the count of duplicates, the count and the kinds of redactions, and the excluded records with their reason. It has no secret value.
- This function makes no model call. It does not use a model to classify.

## Required tests

Write these tests in `tests/test_dream_prepare.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_prepare.PrepareTests.test_duplicates_removed`
- `test_dream_prepare.PrepareTests.test_chunks_are_deterministic`
- `test_dream_prepare.PrepareTests.test_chunk_respects_budget`
- `test_dream_prepare.PrepareTests.test_redaction_before_chunking`
- `test_dream_prepare.PrepareTests.test_oversized_record_split`
- `test_dream_prepare.PrepareTests.test_exclusions_reported_without_values`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `15-records`: define the normalized record, the coverage report and the adapter interface.
- `17-redaction`: remove secrets and restricted files before any data leaves the machine.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- `prepare(records, config, *, strict=False, prompt_allowance=4000)`. The configuration has no key for the strict mode and no key for the prompt allowance. The caller gives them as keyword arguments.
- If `safety.filter_secrets` is false, `prepare` does not look for secret-like values. It still excludes a record whose locator is a restricted file name. The report shows `filter_secrets`.
- A redacted record keeps the `evidence_id` and the `content_hash` of the source record. Its `content` is the clean text.
- A part of a split record is a new record with its own `evidence_id`. `part_of` has the identifier of the full record. The line numbers of a part are counted in the clean text.
