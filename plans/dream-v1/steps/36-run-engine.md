---
id: 36-run-engine
status: done
depends_on: [12-state-store, 13-locks]
touches:
  - src/dream/engine.py
  - tests/test_dream_engine.py
  - plans/dream-v1/steps/36-run-engine.md
lane: none
gate: bash scripts/gate.sh test_dream_engine.EngineTests.test_state_transitions test_dream_engine.EngineTests.test_invalid_transition_rejected test_dream_engine.EngineTests.test_resume_after_crash test_dream_engine.EngineTests.test_phase_needs_upstream_results test_dream_engine.EngineTests.test_artifacts_are_private test_dream_engine.EngineTests.test_manifest_has_hashes
claimed_by: ""
claimed_at: ""
evidence: "bash scripts/gate.sh with the six named tests of test_dream_engine.EngineTests: 308 tests OK (2 skipped), each named test OK, gate ok. 2026-12-02."
---

# Track a run and its phases as a state machine that survives a restart

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/engine.py`: class `Run` over the state store. Run states: `prepared`, `submitted`, `running`, `partially_completed`, `failed`, `expired`, `cancelled`, `validating`, `ready_for_review`, `stale`, `applied`. Phase names: `extract`, `consolidate`, `critique`. Request states are separate from phase states.
- Give one table of the permitted transitions. Any other transition raises `DreamError`.
- Artifacts are files in `state_dir()/runs/<run id>/` with private permissions: `snapshot.json`, `chunks.json`, `requests-<phase>.json`, `results-<phase>.json`, `manifest.json`. Write each file to a temporary name and then `os.replace` it. Write the file before the state changes in the database.
- `next_step(run)` reads only the database and the artifacts, and returns what to do next. A new process can continue a run at any point.
- A phase cannot start until the results of the phase before it are stored and parsed.
- `manifest.json` is the audit record: run id, repository identity, HEAD, snapshot hash, mode, provider, models, contract version, coverage, the hash of each artifact, and later the approvals and the before and after hashes of applied files. It has no credential and no raw content.
- A run identifier is a UTC time stamp plus 6 random hexadecimal characters.

## Required tests

Write these tests in `tests/test_dream_engine.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_engine.EngineTests.test_state_transitions`
- `test_dream_engine.EngineTests.test_invalid_transition_rejected`
- `test_dream_engine.EngineTests.test_resume_after_crash`
- `test_dream_engine.EngineTests.test_phase_needs_upstream_results`
- `test_dream_engine.EngineTests.test_artifacts_are_private`
- `test_dream_engine.EngineTests.test_manifest_has_hashes`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `12-state-store`: store runs, requests, decisions and watermarks in SQLite.
- `13-locks`: give one lock for each repository and one lock for collection.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
