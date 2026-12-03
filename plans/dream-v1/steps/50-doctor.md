---
id: 50-doctor
status: blocked
depends_on: [18-policy, 19-cli-grammar, 31-provider-base, 32-pricing-budget]
touches:
  - src/dream/commands/doctor.py
  - tests/test_dream_doctor.py
  - plans/dream-v1/steps/50-doctor.md
lane: none
gate: bash scripts/gate.sh test_dream_doctor.DoctorTests.test_reports_each_section test_dream_doctor.DoctorTests.test_key_value_never_printed test_dream_doctor.DoctorTests.test_missing_adapter_reported test_dream_doctor.DoctorTests.test_exit_code_when_a_check_fails test_dream_doctor.DoctorTests.test_no_network_call
claimed_by: ""
claimed_at: ""
evidence: ""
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

(none)
