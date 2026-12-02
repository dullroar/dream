---
id: 12-state-store
status: done
depends_on: []
touches:
  - src/dream/state.py
  - tests/test_dream_state.py
  - plans/dream-v1/steps/12-state-store.md
lane: none
gate: bash scripts/gate.sh test_dream_state.StateTests.test_private_permissions test_dream_state.StateTests.test_schema_version_recorded test_dream_state.StateTests.test_reopen_keeps_data test_dream_state.StateTests.test_request_id_is_unique_per_run test_dream_state.StateTests.test_newer_schema_refused
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step printed 'gate ok' on Linux. 53 tests ran (2 skipped), and the 5 named tests passed."
---

# Store runs, requests, decisions and watermarks in SQLite

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/state.py`: class `StateStore` opens `state.db` in `userdirs.state_dir()` with `sqlite3`. Create the directory with `userdirs.ensure_private`. On POSIX the database file has mode 0600.
- Tables: `meta` (schema version), `runs` (run id, clone id, worktree id, repository root, mode, provider, HEAD, snapshot hash, state, times), `phases` (run id, phase name, state, batch id, times, error), `requests` (run id, phase, request id, state, attempts, input tokens, output tokens, cost, error), `watermarks` (clone id, source name, value, run id), `decisions` (clone id, action fingerprint, decision, evidence hash, run id, time) and `costs` (run id, phase, estimated, actual, currency, price date).
- The pair (run id, request id) is unique. A second insert of the same pair fails. Later steps use this to prevent a duplicate submission.
- Each write method commits before it returns. Use one transaction for each method.
- If the database has a newer schema version than the code, raise `DreamError`. Do not change the file.
- Give methods to create a run, set a run state, add and update a phase, add and update a request, read and write a watermark, and add and read a decision. Later steps add queries only through this class.
- Never store a credential. Never store raw source content in the database: run artifacts are files in `state_dir()/runs/<run id>/`.

## Required tests

Write these tests in `tests/test_dream_state.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_state.StateTests.test_private_permissions`
- `test_dream_state.StateTests.test_schema_version_recorded`
- `test_dream_state.StateTests.test_reopen_keeps_data`
- `test_dream_state.StateTests.test_request_id_is_unique_per_run`
- `test_dream_state.StateTests.test_newer_schema_refused`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- The repository skeleton: `src/dream/errors.py`, `src/dream/userdirs.py`, `src/dream/adapters/__init__.py`, `scripts/gate.sh`.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
