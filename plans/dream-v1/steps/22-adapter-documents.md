---
id: 22-adapter-documents
status: done
depends_on: [15-records, 16-path-safety, 17-redaction]
touches:
  - src/dream/adapters/documents.py
  - tests/test_dream_adapter_documents.py
  - plans/dream-v1/steps/22-adapter-documents.md
lane: none
gate: bash scripts/gate.sh test_dream_adapter_documents.DocumentsAdapterTests.test_instruction_files_found test_dream_adapter_documents.DocumentsAdapterTests.test_trust_classes test_dream_adapter_documents.DocumentsAdapterTests.test_skipped_directories test_dream_adapter_documents.DocumentsAdapterTests.test_restricted_file_excluded
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step (bash scripts/gate.sh with the four required tests) gave 'gate ok'. The full suite ran 203 tests, OK, 2 skipped. Each required test ran by name, OK."
---

# Read the instructions, skills and documents of the repository

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/adapters/documents.py`: read these files of the target repository when they exist. Instructions (trust `instructions`): `AGENTS.md` and `CLAUDE.md` at all depths, `.claude/rules/**`, `.github/copilot-instructions.md`, `.github/instructions/**`, and the `SKILL.md` files below `.claude/skills`, `.agents/skills` and `.github/skills`.
- Documents (trust `approved_spec`): `README*`, and the Markdown files below `docs/`, `specs/`, `plans/` and `adr/`. Do not read below the memory directory: adapter `repository_memory` reads it.
- Skip the directories of `pathsafe.is_skipped_dir`. Exclude a file when `redact.is_restricted_path` is true, and count it in `excluded`.
- The watermark is a map from path to content hash, as in the memory adapter.
- This adapter does not read source code. A later step reads a source file only to verify one claim.
- The module has the attribute `ADAPTER` (an instance). `dream.adapters.load_adapters()` finds it by the module name.

## Required tests

Write these tests in `tests/test_dream_adapter_documents.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_adapter_documents.DocumentsAdapterTests.test_instruction_files_found`
- `test_dream_adapter_documents.DocumentsAdapterTests.test_trust_classes`
- `test_dream_adapter_documents.DocumentsAdapterTests.test_skipped_directories`
- `test_dream_adapter_documents.DocumentsAdapterTests.test_restricted_file_excluded`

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
