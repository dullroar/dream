---
id: 28-snapshot
status: done
depends_on: [12-state-store, 20-adapter-memory, 21-adapter-git, 22-adapter-documents, 26-adapter-earlier-dreams]
touches:
  - src/dream/snapshot.py
  - tests/test_dream_snapshot.py
  - plans/dream-v1/steps/28-snapshot.md
lane: none
gate: bash scripts/gate.sh test_dream_snapshot.SnapshotTests.test_same_input_same_snapshot_hash test_dream_snapshot.SnapshotTests.test_changed_file_in_delta_only test_dream_snapshot.SnapshotTests.test_prompt_version_change_invalidates test_dream_snapshot.SnapshotTests.test_no_change_detected test_dream_snapshot.SnapshotTests.test_missing_adapter_reported
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step passed (287 tests OK, 2 skipped; the 5 named tests OK; gate ok)."
---

# Take a snapshot of all sources and find what changed since the last dream

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/snapshot.py`: function `take(identity, config, store, home)` runs each adapter from `adapters.load_adapters()` that the configuration permits. It returns a `Snapshot`: HEAD, the hash of each file that a record came from, the coverage of each source, the new watermark of each source, and the versions (record schema, prompts, output schemas, policy-relevant configuration).
- A module that `load_adapters()` reports as missing appears in the coverage list as `unavailable` with the reason `adapter not implemented`.
- `snapshot_hash` is a SHA-256 over a canonical JSON form (sorted keys, no whitespace). The same input gives the same hash.
- `delta` is the list of records that are new or changed against the stored watermarks, plus the deleted paths. `has_relevant_change` is false when the delta is empty and no version changed.
- A changed prompt version, schema version or policy-relevant configuration value makes `has_relevant_change` true and marks all records as in scope. Read the versions through a function argument with a default, so that this step does not depend on the prompt files.
- This function makes no model call and no network call.

## Required tests

Write these tests in `tests/test_dream_snapshot.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_snapshot.SnapshotTests.test_same_input_same_snapshot_hash`
- `test_dream_snapshot.SnapshotTests.test_changed_file_in_delta_only`
- `test_dream_snapshot.SnapshotTests.test_prompt_version_change_invalidates`
- `test_dream_snapshot.SnapshotTests.test_no_change_detected`
- `test_dream_snapshot.SnapshotTests.test_missing_adapter_reported`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `12-state-store`: store runs, requests, decisions and watermarks in SQLite.
- `20-adapter-memory`: read the `memory/` folder of the repository, at all depths.
- `21-adapter-git`: read the Git history since the last dream.
- `22-adapter-documents`: read the instructions, skills and documents of the repository.
- `26-adapter-earlier-dreams`: read the decisions of earlier dreams for the repository.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- `take` only reads the state store. Call `snapshot.save_watermarks(store, snapshot)` after the dream completes.
- The snapshot keeps its versions and file hashes in the watermark with the source name `snapshot`.
- The default of the `versions` argument does not know the prompt version or the output schema version. The orchestrator must give a function that returns the keys `record_schema`, `prompts` and `output_schemas`.
- For the adapter of the earlier dreams, `take` reads the database of the `store` argument.
