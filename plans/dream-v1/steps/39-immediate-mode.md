---
id: 39-immediate-mode
status: done
depends_on: [19-cli-grammar, 31-provider-base, 38-orchestrator, 41-validation]
touches:
  - src/dream/sync_runner.py
  - src/dream/commands/now.py
  - src/dream/commands/authorize.py
  - src/dream/provider_select.py
  - tests/test_dream_now.py
  - plans/dream-v1/steps/39-immediate-mode.md
lane: none
gate: bash scripts/gate.sh test_dream_now.ImmediateModeTests.test_full_run_reaches_ready_for_review test_dream_now.ImmediateModeTests.test_failure_is_resumable test_dream_now.ImmediateModeTests.test_no_change_makes_zero_calls test_dream_now.ImmediateModeTests.test_not_authorized_makes_zero_calls test_dream_now.ImmediateModeTests.test_no_batch_method_called test_dream_now.ImmediateModeTests.test_budget_error_stops_before_phase test_dream_now.ImmediateModeTests.test_authorize_command_writes_policy
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step printed 'gate ok'. The full suite ran 487 tests with no failure (2 skipped). Each of the 7 named tests passed."
---

# Implement `dream-now`: the full pipeline with standard requests

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/provider_select.py`: function `get_provider(config)` returns the provider object for the configured name. Import `dream.providers.openai` or `dream.providers.anthropic` only when that name is chosen. If the module does not exist yet, raise `UsageError`. Tests pass a `FakeProvider` and do not use this function for the pipeline.
- `src/dream/sync_runner.py`: function `run_now(run, provider)` sends the requests of each phase one at a time with `provider.send`, stores each result at once (a checkpoint), and then goes to the next phase. After the last phase it calls `validation.validate_actions` and sets the state `ready_for_review`.
- After a failure, a second call continues from the stored results. A request with a stored result is not sent again.
- This mode never calls a batch method of the provider. Prove it with `FakeProvider.calls`.
- `src/dream/commands/now.py`: resolve the repository, load the configuration, call `orchestrator.start` and `run_now`, and print a short result: the run id, the state, the estimated and actual cost, and the command to review.
- `src/dream/commands/authorize.py`: call `policy.authorize` or `policy.revoke` for the repository. Show what will be sent to which provider before it writes. With `--json`, print the entry.
- Bound the work: stop when the number of requests is more than `max_batch_requests`, and tell the user.

## Required tests

Write these tests in `tests/test_dream_now.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_now.ImmediateModeTests.test_full_run_reaches_ready_for_review`
- `test_dream_now.ImmediateModeTests.test_failure_is_resumable`
- `test_dream_now.ImmediateModeTests.test_no_change_makes_zero_calls`
- `test_dream_now.ImmediateModeTests.test_not_authorized_makes_zero_calls`
- `test_dream_now.ImmediateModeTests.test_no_batch_method_called`
- `test_dream_now.ImmediateModeTests.test_budget_error_stops_before_phase`
- `test_dream_now.ImmediateModeTests.test_authorize_command_writes_policy`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `19-cli-grammar`: define the full command grammar and one module for each command.
- `31-provider-base`: define the provider interface, the HTTP transport and a fake provider.
- `38-orchestrator`: run preflight, snapshot and prepare, and stop early when nothing changed.
- `41-validation`: validate the model output against the real repository.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- `commands/now.py` and `commands/authorize.py` have the function `execute()`, which does the work. `run()` is still the stub in each file, as in `commands/purge.py`. The test `test_dream_cli.CliTests.test_all_subcommands_parse` requires the stub, and `tests/test_dream_cli.py` is not in the `touches` of this step. A later step that can change that test must make `run()` return `execute(args, config)`.
- `sync_runner.run_now(run, provider, config=None, *, identity=None, table=None, lock_held=False)` returns a `NowResult`. It takes the repository lock and calls `policy.check` before it sends a request. It does not save a watermark and it does not store the validated actions: the artifact names of a run are fixed in `engine.py`. The review step can call `validation.validate_actions` again.
- A provider call that raises a `ProviderError` which is not retryable leaves the request open. The next call of `run_now` sends that request again.
