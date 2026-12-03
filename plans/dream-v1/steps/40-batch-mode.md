---
id: 40-batch-mode
status: done
depends_on: [39-immediate-mode]
touches:
  - src/dream/batch_runner.py
  - src/dream/commands/submit.py
  - src/dream/commands/status.py
  - src/dream/commands/collect.py
  - src/dream/commands/cancel.py
  - tests/test_dream_batch.py
  - plans/dream-v1/steps/40-batch-mode.md
lane: none
gate: bash scripts/gate.sh test_dream_batch.BatchModeTests.test_submit_returns_after_submission test_dream_batch.BatchModeTests.test_resume_does_not_submit_again test_dream_batch.BatchModeTests.test_collect_out_of_order_and_partial test_dream_batch.BatchModeTests.test_duplicate_collect_is_harmless test_dream_batch.BatchModeTests.test_expired_and_cancelled test_dream_batch.BatchModeTests.test_restart_between_phases test_dream_batch.BatchModeTests.test_no_standard_request_made test_dream_batch.BatchModeTests.test_ambiguous_submit_not_resubmitted test_dream_batch.BatchModeTests.test_downstream_phase_waits_for_upstream test_dream_batch.BatchModeTests.test_status_lists_authorized_repositories test_dream_batch.BatchModeTests.test_collect_lock_prevents_overlap test_dream_batch.BatchModeTests.test_cancel_reports_provider_outcome test_dream_batch.BatchModeTests.test_requests_equal_immediate_mode
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step (bash scripts/gate.sh with the 13 named tests) passed: 517 product tests OK (2 skipped), each named test OK, context checks ok, secret guard 0 findings, 'gate ok'."
---

# Implement `dream`: submit, status, collect and cancel with the Batch API

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/batch_runner.py`: `submit_phase(run, provider, phase)` stores the requests and the deterministic batch label first, then calls `provider.submit_batch`, then stores the batch identifier. If the call raises `AmbiguousSubmitError`, set the phase to a state that means `submit not confirmed`. Store the time before the submit call. The next command calls `provider.find_batch(label, submitted_after, request_count)`. It submits again only when the answer is `none`. For the answer `uncertain` it stops with a message for the user and submits nothing.
- `collect(run, provider)`: read the batch status. When results are available, pass them to `phases.accept_results` by request identifier. Handle partial results, an expired batch and a cancelled batch. Then, if the phase is complete and valid, submit the next phase. If requests remain and can be retried, check the budget and submit only those requests as a new batch.
- A second `collect` for the same state changes nothing and submits nothing.
- This mode never calls `provider.send`. There is no code path from batch mode to a standard request. Prove it with `FakeProvider.calls` in each test.
- After the last phase, `collect` calls `validation.validate_actions` and sets `ready_for_review`. If HEAD or a snapshot file changed since the submit, the validation result decides: the run stays reviewable, and the changed actions are marked stale.
- `commands/submit.py`: start or resume a run with `orchestrator.start`, submit the first phase and return at once. Print the run id and the real state.
- `commands/collect.py`: take `locks.collect_lock()`. Collect the run of the current repository, or with `--all` each unfinished run of each authorized repository. One failure does not stop the other runs. The command is safe to run from a scheduler.
- `commands/status.py`: list the pending and completed runs. With `--all`, list them for all authorized repositories. It makes no provider call.
- `commands/cancel.py`: call `provider.cancel_batch`, then read the status and report the real outcome. Say that cost already accrued can remain, and that cancel does not delete data at the provider.
- Test that the stored requests of a batch run equal the stored requests of an immediate run for the same input.

## Required tests

Write these tests in `tests/test_dream_batch.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_batch.BatchModeTests.test_submit_returns_after_submission`
- `test_dream_batch.BatchModeTests.test_resume_does_not_submit_again`
- `test_dream_batch.BatchModeTests.test_collect_out_of_order_and_partial`
- `test_dream_batch.BatchModeTests.test_duplicate_collect_is_harmless`
- `test_dream_batch.BatchModeTests.test_expired_and_cancelled`
- `test_dream_batch.BatchModeTests.test_restart_between_phases`
- `test_dream_batch.BatchModeTests.test_no_standard_request_made`
- `test_dream_batch.BatchModeTests.test_ambiguous_submit_not_resubmitted`
- `test_dream_batch.BatchModeTests.test_downstream_phase_waits_for_upstream`
- `test_dream_batch.BatchModeTests.test_status_lists_authorized_repositories`
- `test_dream_batch.BatchModeTests.test_collect_lock_prevents_overlap`
- `test_dream_batch.BatchModeTests.test_cancel_reports_provider_outcome`
- `test_dream_batch.BatchModeTests.test_requests_equal_immediate_mode`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `39-immediate-mode`: implement `dream-now`: the full pipeline with standard requests.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- The batch ledger is the file `batches.json` in the run directory. It records the label, the submit time, the request identifiers, the state and the batch identifier of each batch. `engine.ARTIFACT_NAMES` does not list it, thus the manifest does not hash it.
- A submit that is not confirmed sets the error column of the phase to `submit not confirmed`. The phase states of `engine` have no such state.
- The stale mark is a field `stale` on a validated action or on a rejected entry. It comes from `git diff --name-only <run head>`. Nothing persists it.
