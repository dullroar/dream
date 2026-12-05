---
id: 19-cli-grammar
status: done
depends_on: [10-config]
touches:
  - src/dream/cli.py
  - tests/test_dream_cli_smoke.py
  - tests/test_dream_cli.py
  - src/dream/commands/submit.py
  - src/dream/commands/now.py
  - src/dream/commands/status.py
  - src/dream/commands/collect.py
  - src/dream/commands/review.py
  - src/dream/commands/apply.py
  - src/dream/commands/cancel.py
  - src/dream/commands/doctor.py
  - src/dream/commands/purge.py
  - src/dream/commands/authorize.py
  - plans/archive/dream-v1/steps/19-cli-grammar.md
lane: none
gate: bash scripts/gate.sh test_dream_cli.CliTests.test_all_subcommands_parse test_dream_cli.CliTests.test_submit_alias test_dream_cli.CliTests.test_dream_now_entry test_dream_cli.CliTests.test_common_options test_dream_cli.CliTests.test_error_gives_exit_code test_dream_cli.CliTests.test_json_error_output
claimed_by: claude cli-default
claimed_at: "2026-12-03T00:05:02Z"
evidence: gate passed 2026-12-03 (driver-verified)
---

# Define the full command grammar and one module for each command

Read `AGENTS.md` and `plans/archive/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/cli.py`: replace the stub with `argparse` subcommands. `dream` with no subcommand is the same as `dream submit`. The subcommands are `submit`, `status`, `collect`, `review`, `apply`, `cancel`, `doctor`, `purge`, `authorize` and `now`. The entry point `dream-now` is the same as `dream now`.
- Common options: `--repo PATH` (default: the current directory), `--run RUN_ID`, `--json`, `--dry-run`, `--max-cost-usd`, `--full-audit`. `collect` and `status` have `--all` (all authorized repositories). `apply` has `--actions ID[,ID...]` and `--all-approved`. `authorize` has `--provider`, `--classification`, `--allow-transcripts` and `--revoke`.
- Each command is a module `src/dream/commands/<name>.py` with two functions: `configure(parser)` adds the options of that command to its subparser, and `run(args, config) -> int` does the work. `cli.py` calls `configure` for each command. In this step each `run` function raises `DreamError('not implemented', EXIT_NOT_IMPLEMENTED)`. A later step fills each module. Only this step changes `cli.py`.
- `main` catches `DreamError`, prints the message to stderr and returns the exit code of the error. With `--json` it prints one JSON object `{"error": ..., "exit_code": ...}` to stdout.
- Write the grammar in the docstring of `cli.py`. It must be unambiguous: a repository path is always `--repo`, never a positional argument.

## Required tests

Write these tests in `tests/test_dream_cli.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_cli.CliTests.test_all_subcommands_parse`
- `test_dream_cli.CliTests.test_submit_alias`
- `test_dream_cli.CliTests.test_dream_now_entry`
- `test_dream_cli.CliTests.test_common_options`
- `test_dream_cli.CliTests.test_error_gives_exit_code`
- `test_dream_cli.CliTests.test_json_error_output`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `10-config`: load and validate the configuration.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
