---
id: 50-doctor
status: done
depends_on: [18-policy, 19-cli-grammar, 31-provider-base, 32-pricing-budget]
touches:
  - src/dream/commands/doctor.py
  - tests/test_dream_doctor.py
  - plans/dream-v1/steps/50-doctor.md
lane: none
gate: bash scripts/gate.sh test_dream_doctor.DoctorTests.test_reports_each_section test_dream_doctor.DoctorTests.test_key_value_never_printed test_dream_doctor.DoctorTests.test_missing_adapter_reported test_dream_doctor.DoctorTests.test_exit_code_when_a_check_fails test_dream_doctor.DoctorTests.test_no_network_call
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step passed (gate ok; full suite 519 tests OK, 2 skipped; the five named tests OK)."
---

# Implement `dream doctor`

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/commands/doctor.py`: print one line for each check, with `ok`, `warn` or `fail`. With `--json`, print a list of objects.
- Checks: Python version; configuration file loads; models are set; the provider key variable is set (print only `set` or `not set`); the price table has the configured models and its date; state directory permissions; the repository is found and its authorization state; each adapter from `load_adapters()` with its coverage for this repository; the adapters that are not implemented; the installed skill files in each user skill directory and a name conflict if a file there is not ours.
- The command makes no network call and no model call.
- The exit code is 1 when a check fails, and 0 when there are only warnings.

## Required tests

Write these tests in `tests/test_dream_doctor.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_doctor.DoctorTests.test_reports_each_section`
- `test_dream_doctor.DoctorTests.test_key_value_never_printed`
- `test_dream_doctor.DoctorTests.test_missing_adapter_reported`
- `test_dream_doctor.DoctorTests.test_exit_code_when_a_check_fails`
- `test_dream_doctor.DoctorTests.test_no_network_call`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `18-policy`: deny cloud submission until the user authorizes the repository and the provider.
- `19-cli-grammar`: define the full command grammar and one module for each command.
- `31-provider-base`: define the provider interface, the HTTP transport and a fake provider.
- `32-pricing-budget`: estimate the cost and enforce the cost ceiling.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

Status: blocked on 2026-12-03. The step needs a change in a file outside its `touches`.

What is done:

- `src/dream/commands/doctor.py` has all the checks of this step.
- `tests/test_dream_doctor.py` has the five required tests and 12 more tests. All 17 tests pass: `PYTHONPATH=src:tests python3 -m unittest -q test_dream_doctor`.

What blocks the gate:

- The gate runs all tests first. One test of step `19-cli-grammar` fails: `test_dream_cli.CliTests.test_all_subcommands_parse`, subtest `command='doctor'`.
- File: `tests/test_dream_cli.py`, lines 55 to 59. For each command, the test calls `module.run(args, Config())` and requires a `DreamError` with the text "not implemented".
- Reason: this test requires that each command module is a stub. A real `doctor.run` returns an exit code and raises no error. The two requirements cannot be true at the same time. Each later command step has the same conflict.
- All other tests pass (460 tests, 1 failure, 2 skips).

A second defect in the same test: with a real `doctor.run`, the test runs the doctor checks against the real home directory, because `CliTests` does not replace the home directory. This is against the rule "No test reads or writes the real home". The correction below removes this call.

Necessary correction (operator, or a correction step with `tests/test_dream_cli.py` in its `touches`):

- In `test_all_subcommands_parse`, do the "not implemented" assertion only for the commands that are stubs, or remove that assertion. Do not call the real `run` of an implemented command in this test.

Second check on 2026-12-03 by another agent: the gate result is the same (460 tests, 1 failure, 2 skips). No branch has a later change to `tests/test_dream_cli.py`. The step stays blocked. There is no correct change inside `touches` that makes the gate pass.

Third check on 2026-12-03 by another agent: the result is the same. `tests/test_dream_cli.py` has only the commit of step `19-cli-grammar` on all branches. Do not run this step again before the operator makes the correction. A new run of the loop cannot change the result.

After the correction:

1. Run the gate of this step.
2. Set `status: done` and fill `evidence`.

Result on 2026-12-03: the operator corrected `tests/test_dream_cli.py` (commit 634b177). The gate passes. The step is done.
