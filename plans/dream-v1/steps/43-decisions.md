---
id: 43-decisions
status: done
depends_on: [12-state-store, 42-review]
touches:
  - src/dream/decisions.py
  - tests/test_dream_decisions.py
  - plans/dream-v1/steps/43-decisions.md
lane: none
gate: bash scripts/gate.sh test_dream_decisions.DecisionTests.test_rejected_action_not_proposed_again test_dream_decisions.DecisionTests.test_new_evidence_permits_it_again test_dream_decisions.DecisionTests.test_pending_survives_restart test_dream_decisions.DecisionTests.test_decisions_are_per_clone
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step passed (bash scripts/gate.sh with the four named tests; 510 tests OK, 2 skipped; gate ok)."
---

# Remember approvals and rejections across runs

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/decisions.py`: functions `approve(run, action_ids)`, `reject(run, action_ids, reason)` and `pending(clone_id)`.
- The fingerprint of an action is a hash of the operation, the kind, the target and a normalized form of the content (whitespace collapsed). Store it with a hash of the sorted evidence identifiers.
- `filter_rejected(actions, clone_id)`: remove an action whose fingerprint was rejected, unless its evidence has at least one identifier that the rejected action did not have. Return the removed actions, so that the report can count them.
- An action that the user did not decide stays `pending`. A later run shows it again from the store and does not pay for it again.
- Review state and apply state are separate fields.

## Required tests

Write these tests in `tests/test_dream_decisions.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_decisions.DecisionTests.test_rejected_action_not_proposed_again`
- `test_dream_decisions.DecisionTests.test_new_evidence_permits_it_again`
- `test_dream_decisions.DecisionTests.test_pending_survives_restart`
- `test_dream_decisions.DecisionTests.test_decisions_are_per_clone`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `12-state-store`: store runs, requests, decisions and watermarks in SQLite.
- `42-review`: write the report, the action manifest and the patch.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- The `decisions` table has no column for the evidence identifiers, the action data or the apply state. `src/dream/decisions.py` keeps them in one private JSON file for each clone in `state_dir()/decisions/`. The newest row of the table gives the review state.
- `record_proposed(run)` keeps the validated actions of a run as `pending`. `set_apply_state(clone_id, fingerprints, state)` is for step 44.
