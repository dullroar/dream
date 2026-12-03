---
id: 38-orchestrator
status: done
depends_on: [13-locks, 18-policy, 28-snapshot, 29-prepare, 36-run-engine, 37-phases]
touches:
  - src/dream/orchestrator.py
  - tests/test_dream_orchestrator.py
  - plans/dream-v1/steps/38-orchestrator.md
lane: none
gate: bash scripts/gate.sh test_dream_orchestrator.OrchestratorTests.test_dry_run_inventory_makes_no_call test_dream_orchestrator.OrchestratorTests.test_not_authorized_stops_before_snapshot_leaves test_dream_orchestrator.OrchestratorTests.test_no_change_exits_with_zero_requests test_dream_orchestrator.OrchestratorTests.test_full_audit_overrides_no_change test_dream_orchestrator.OrchestratorTests.test_lock_held_gives_locked_error test_dream_orchestrator.OrchestratorTests.test_estimate_shown_before_paid_work test_dream_orchestrator.OrchestratorTests.test_coverage_in_report
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step printed 'gate ok'. 399 tests ran, 2 skipped, 0 failed. The 7 required tests passed by name."
---

# Run preflight, snapshot and prepare, and stop early when nothing changed

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/orchestrator.py`: function `start(identity, config, store, provider, mode, options)` does the steps before any paid work: take the repository lock, call `policy.check`, load the earlier state, take the snapshot, prepare the chunks, estimate the cost of all phases and call `budget.check`.
- With `--dry-run`: no policy entry is needed, nothing is sent, and the function returns the inventory (coverage of each source, counts, exclusions, estimated tokens and cost). This is the local-only preflight.
- When `snapshot.has_relevant_change` is false, return the result `no_new_input` with zero requests. No model call happens, also not for classification. `--full-audit` overrides this, and the output states the estimated cost first.
- If an unfinished run exists for the same worktree, return that run and do not start a new one. The commands use this to resume.
- The result types are distinct: `no_new_input`, `no_changes_proposed`, `sources_unavailable`, `failed`, `started`.
- The function takes the provider as an argument. It never chooses the provider from the invoking agent.

## Required tests

Write these tests in `tests/test_dream_orchestrator.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_orchestrator.OrchestratorTests.test_dry_run_inventory_makes_no_call`
- `test_dream_orchestrator.OrchestratorTests.test_not_authorized_stops_before_snapshot_leaves`
- `test_dream_orchestrator.OrchestratorTests.test_no_change_exits_with_zero_requests`
- `test_dream_orchestrator.OrchestratorTests.test_full_audit_overrides_no_change`
- `test_dream_orchestrator.OrchestratorTests.test_lock_held_gives_locked_error`
- `test_dream_orchestrator.OrchestratorTests.test_estimate_shown_before_paid_work`
- `test_dream_orchestrator.OrchestratorTests.test_coverage_in_report`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `13-locks`: give one lock for each repository and one lock for collection.
- `18-policy`: deny cloud submission until the user authorizes the repository and the provider.
- `28-snapshot`: take a snapshot of all sources and find what changed since the last dream.
- `29-prepare`: normalize, deduplicate, redact and chunk the records.
- `36-run-engine`: track a run and its phases as a state machine that survives a restart.
- `37-phases`: run the extract, consolidate and critique phases over any transport.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- `start` takes the repository lock and releases it before it returns. A caller that holds the lock sets `Options(lock_held=True)`.
- A dry run takes no lock, needs no policy entry and writes nothing. Its result type is `inventory`.
- `start` does not apply `--max-cost-usd`. The command puts the value in the configuration before the call.
- `start` saves no watermark. `snapshot.json` of the run has the watermarks, the versions and the file hashes for the step that saves them.
- A full audit gives `snapshot.take` a view of the state store with no watermark. Thus each adapter reads its source from the start.
- Records with the trust `transcript` need the policy source `transcripts`. If the entry does not have it, `start` raises `NotAuthorizedError` before the prepare step.
- An unfinished run with a different mode or a different provider raises `UsageError`. The tool does not continue it.
- The critique phase is on by default (`Options(critique=True)`). The configuration has no key for it.
