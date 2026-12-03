---
id: 15-records
status: done
depends_on: [14-schema-check]
touches:
  - src/dream/records.py
  - src/dream/adapters/base.py
  - src/dream/schemas/record.schema.json
  - tests/test_dream_records.py
  - plans/dream-v1/steps/15-records.md
lane: none
gate: bash scripts/gate.sh test_dream_records.RecordTests.test_evidence_id_is_stable test_dream_records.RecordTests.test_record_matches_schema test_dream_records.RecordTests.test_coverage_states test_dream_records.RecordTests.test_trust_order
claimed_by: ""
claimed_at: ""
evidence: "gate passed 2026-12-02: bash scripts/gate.sh with the 4 named tests of RecordTests; 119 tests OK (2 skipped), gate ok"
---

# Define the normalized record, the coverage report and the adapter interface

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/records.py`: frozen dataclass `Record` with `schema_version`, `evidence_id`, `source` (the adapter name), `trust`, `clone_id`, `locator` (a path relative to the repository, or a session identifier), `start` and `end` (line numbers or record numbers, 0 when not used), `timestamp` (UTC ISO 8601 or empty), `content_hash` (SHA-256 of the content) and `content`.
- `evidence_id` is `E-` plus the first 16 hexadecimal characters of the SHA-256 of `source`, `locator`, `start`, `end` and `content_hash`. The same input gives the same identifier on each run and each machine.
- `trust` is one of these values, from the strongest evidence to the weakest: `implementation`, `approved_spec`, `instructions`, `shared_memory`, `agent_memory`, `transcript`, `inference`. Give a function that compares two values. This order is for evidence. It is not an order of instructions.
- Frozen dataclass `Coverage` with `source`, `status` (`complete`, `partial`, `unavailable`, `disabled` or `failed`), `reason`, `found`, `read`, `excluded` and `format_version`.
- `src/dream/adapters/base.py`: class `SourceContext` (the `RepoIdentity`, the configuration, a `home` path for the agent stores, the watermark of the source) and the abstract class `SourceAdapter` with `name`, `collect(context)` that returns `(records, coverage, new_watermark)`. An adapter never raises for bad source data: it returns `partial` or `failed` with a reason.
- An adapter is read-only. State this in the docstring of the class. An adapter takes `home` from the context and never calls `Path.home()` itself, so that tests use a temporary directory.
- `src/dream/schemas/record.schema.json`: the schema of a record in JSON. `Record.to_dict()` output passes `schema_check.validate` with it.

## Required tests

Write these tests in `tests/test_dream_records.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_records.RecordTests.test_evidence_id_is_stable`
- `test_dream_records.RecordTests.test_record_matches_schema`
- `test_dream_records.RecordTests.test_coverage_states`
- `test_dream_records.RecordTests.test_trust_order`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `14-schema-check`: validate JSON data against a small subset of JSON Schema.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
