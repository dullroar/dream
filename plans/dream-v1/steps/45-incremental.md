---
id: 45-incremental
status: done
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
evidence: "2026-12-03: the step gate (bash scripts/gate.sh with the 6 named tests) passed: gate ok. The full suite (bash scripts/gate.sh) passed: 558 tests OK, gate ok."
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

Status: done (2026-12-03). The blocker below is resolved. `tests/test_dream_batch.py` now uses `full_audit=True` (merged from `plan/dream-v1`). The full suite passes.

Earlier status: blocked. The work in `touches` was done and committed. One test outside `touches` failed.

Done:

- Defect found and corrected: no code path saved a watermark. Thus each dream sent all input again.
- `engine.Run.save_watermarks()` is the one place that moves a watermark. `Run.mark_parsed()` calls it for the last phase of the run, after the results are read and before the phase is set to `parsed`. It reads the watermarks, versions and file hashes from `snapshot.json` of the run. A failed, expired or cancelled run does not reach this point.
- `orchestrator.py`: only the module text changed.
- `tests/test_dream_incremental.py`: the 6 required tests and 2 more. All pass.

Blocker:

- `tests/test_dream_batch.py`, `BatchModeTests.test_requests_equal_immediate_mode` (line 718). The test completes a batch run, then starts an immediate run on the same unchanged repository and expects `started`. The test passed before only because no watermark was ever saved. Now the second start correctly returns `no_new_input`.
- Correction (one line, in a step that has `tests/test_dream_batch.py` in `touches`): change line 718 to `now_run = self.prepared_run(store, mode=orchestrator.MODE_NOW, full_audit=True)`. The test `test_full_audit_after_a_dream_sends_the_same_requests` in `tests/test_dream_incremental.py` proves that a full audit after a dream gives the same requests.
- After that correction, run the gate of this step again. Then set `status: done` and fill `evidence`.
