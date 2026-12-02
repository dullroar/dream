---
id: 45-incremental
status: pending
depends_on: [40-batch-mode, 43-decisions]
touches:
  - src/dream/orchestrator.py
  - src/dream/engine.py
  - tests/test_dream_incremental.py
  - plans/dream-v1/steps/45-incremental.md
lane: none
gate: bash scripts/gate.sh test_dream_incremental.IncrementalTests.test_second_run_with_no_change_makes_zero_calls test_dream_incremental.IncrementalTests.test_one_changed_source_sends_only_its_delta test_dream_incremental.IncrementalTests.test_watermark_advances_only_after_results_are_stored test_dream_incremental.IncrementalTests.test_failed_run_does_not_advance_watermark test_dream_incremental.IncrementalTests.test_contract_change_invalidates test_dream_incremental.IncrementalTests.test_pending_review_is_not_billed_again
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Advance the watermarks correctly and prove that an unchanged repository costs nothing

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- Write the watermark of a source only when the results that came from its records are stored and parsed. Do it in one place, at the end of the last phase. A failed, expired or cancelled run does not move a watermark.
- The watermark moves when the results are stored, not when the user applies them. A run that waits for review is not sent again and is not billed again.
- Add the end-to-end tests with `FakeProvider` in a temporary repository: run a dream; run it again with no change and prove zero provider calls; change one memory file and prove that only the chunks with that file are sent; change the prompt version and prove that the run is not skipped.
- If a test finds a defect in `orchestrator.py` or `engine.py`, correct it in this step. Do not change another module: set the step to `blocked` and name the defect.

## Required tests

Write these tests in `tests/test_dream_incremental.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_incremental.IncrementalTests.test_second_run_with_no_change_makes_zero_calls`
- `test_dream_incremental.IncrementalTests.test_one_changed_source_sends_only_its_delta`
- `test_dream_incremental.IncrementalTests.test_watermark_advances_only_after_results_are_stored`
- `test_dream_incremental.IncrementalTests.test_failed_run_does_not_advance_watermark`
- `test_dream_incremental.IncrementalTests.test_contract_change_invalidates`
- `test_dream_incremental.IncrementalTests.test_pending_review_is_not_billed_again`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `40-batch-mode`: implement `dream`: submit, status, collect and cancel with the Batch API.
- `43-decisions`: remember approvals and rejections across runs.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
