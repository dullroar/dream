---
id: 27-adapter-imported
status: done
depends_on: [15-records, 16-path-safety, 17-redaction]
touches:
  - src/dream/adapters/imported.py
  - tests/test_dream_adapter_imported.py
  - plans/dream-v1/steps/27-adapter-imported.md
lane: none
gate: bash scripts/gate.sh test_dream_adapter_imported.ImportedAdapterTests.test_import_has_provenance test_dream_adapter_imported.ImportedAdapterTests.test_file_outside_import_directory_refused test_dream_adapter_imported.ImportedAdapterTests.test_unknown_format_is_failed
claimed_by: ""
claimed_at: ""
evidence: "bash scripts/gate.sh test_dream_adapter_imported.ImportedAdapterTests.test_import_has_provenance test_dream_adapter_imported.ImportedAdapterTests.test_file_outside_import_directory_refused test_dream_adapter_imported.ImportedAdapterTests.test_unknown_format_is_failed: gate ok, 248 tests, 2 skipped, 2026-12-02"
---

# Read an export file that the user supplies

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/adapters/imported.py`: the user puts export files in `state_dir()/imports/<clone_id>/`. Supported formats in this version: a Markdown file (one record) and a JSON Lines file with the keys `timestamp`, `role` and `text` (one record for each line).
- Each record has trust `agent_memory` for Markdown and `transcript` for JSON Lines. The locator starts with `import:` and has the file name. This is the provenance.
- Apply `redact.redact` to each content. An unknown format gives `failed` with a reason.
- This is the supported path for a store that an adapter cannot read, for example an export of the Copilot server-side memory.
- The module has the attribute `ADAPTER` (an instance). `dream.adapters.load_adapters()` finds it by the module name.

## Required tests

Write these tests in `tests/test_dream_adapter_imported.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_adapter_imported.ImportedAdapterTests.test_import_has_provenance`
- `test_dream_adapter_imported.ImportedAdapterTests.test_file_outside_import_directory_refused`
- `test_dream_adapter_imported.ImportedAdapterTests.test_unknown_format_is_failed`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `15-records`: define the normalized record, the coverage report and the adapter interface.
- `16-path-safety`: check paths before any read or write.
- `17-redaction`: remove secrets and restricted files before any data leaves the machine.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
