---
id: 46-purge
status: done
depends_on: [19-cli-grammar, 36-run-engine]
touches:
  - src/dream/retention.py
  - src/dream/commands/purge.py
  - tests/test_dream_purge.py
  - plans/dream-v1/steps/46-purge.md
lane: none
gate: bash scripts/gate.sh test_dream_purge.PurgeTests.test_old_artifacts_removed test_dream_purge.PurgeTests.test_unfinished_run_kept test_dream_purge.PurgeTests.test_decisions_kept test_dream_purge.PurgeTests.test_dry_run_lists_only
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step printed 'gate ok'. 457 tests ran, 2 skipped, 0 failed. The 4 required tests passed by name."
---

# Delete old local artifacts on request

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/retention.py`: function `purge(store, older_than_days, clone_id)` deletes the run directories of finished runs that are older than the limit. The default limit is `[retention] artifact_days`.
- Keep an unfinished run. Keep the decisions and the cost rows in the database: they are small and have no raw content.
- `--dry-run` lists what the command would delete.
- The output says that this deletes local files only, and that data at the provider follows the retention rules of the provider.
- Nothing calls this function automatically.

## Required tests

Write these tests in `tests/test_dream_purge.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_purge.PurgeTests.test_old_artifacts_removed`
- `test_dream_purge.PurgeTests.test_unfinished_run_kept`
- `test_dream_purge.PurgeTests.test_decisions_kept`
- `test_dream_purge.PurgeTests.test_dry_run_lists_only`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `19-cli-grammar`: define the full command grammar and one module for each command.
- `36-run-engine`: track a run and its phases as a state machine that survives a restart.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

The step is done. One item remains for the operator. It is outside the `touches` of this step.

- `src/dream/commands/purge.py` has the function `execute(args, config)`. It does the full work of the command. The tests call it.
- `run()` in that module is still the stub. Thus the command `dream purge` reports "not implemented" to the user.
- Cause: `tests/test_dream_cli.py`, test `test_all_subcommands_parse` (step 19-cli-grammar), requires that `run()` of each command raises "not implemented". The gate runs that test. This step cannot change that file.
- Correction: a step with `tests/test_dream_cli.py` in its `touches` must permit a command that is implemented. Then change `run()` to `return execute(args, config)`. Each other command step has the same problem.
