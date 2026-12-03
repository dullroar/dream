---
id: 26-adapter-earlier-dreams
status: done
depends_on: [12-state-store, 15-records]
touches:
  - src/dream/adapters/earlier_dreams.py
  - tests/test_dream_adapter_earlier.py
  - plans/dream-v1/steps/26-adapter-earlier-dreams.md
lane: none
gate: bash scripts/gate.sh test_dream_adapter_earlier.EarlierDreamsAdapterTests.test_rejected_and_accepted_returned test_dream_adapter_earlier.EarlierDreamsAdapterTests.test_other_repository_not_returned test_dream_adapter_earlier.EarlierDreamsAdapterTests.test_no_history
claimed_by: ""
claimed_at: ""
evidence: "bash scripts/gate.sh with the three required test names: gate ok, 244 tests OK (2 skipped), 2026-12-02"
---

# Read the decisions of earlier dreams for the repository

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/adapters/earlier_dreams.py`: read the `decisions` table of the state store for the `clone_id`. Return one record for each accepted, rejected, superseded and pending recommendation, with trust `inference`.
- Never return a decision of another `clone_id`.
- No history gives `complete` with `found = 0`.
- The module has the attribute `ADAPTER` (an instance). `dream.adapters.load_adapters()` finds it by the module name.

## Required tests

Write these tests in `tests/test_dream_adapter_earlier.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_adapter_earlier.EarlierDreamsAdapterTests.test_rejected_and_accepted_returned`
- `test_dream_adapter_earlier.EarlierDreamsAdapterTests.test_other_repository_not_returned`
- `test_dream_adapter_earlier.EarlierDreamsAdapterTests.test_no_history`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `12-state-store`: store runs, requests, decisions and watermarks in SQLite.
- `15-records`: define the normalized record, the coverage report and the adapter interface.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
