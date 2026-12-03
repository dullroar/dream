---
id: 20-adapter-memory
status: done
depends_on: [15-records, 16-path-safety]
touches:
  - src/dream/adapters/repository_memory.py
  - tests/test_dream_adapter_memory.py
  - plans/dream-v1/steps/20-adapter-memory.md
lane: none
gate: bash scripts/gate.sh test_dream_adapter_memory.MemoryAdapterTests.test_nested_files_found test_dream_adapter_memory.MemoryAdapterTests.test_missing_directory test_dream_adapter_memory.MemoryAdapterTests.test_empty_directory test_dream_adapter_memory.MemoryAdapterTests.test_untracked_file_read test_dream_adapter_memory.MemoryAdapterTests.test_symlink_outside_not_followed test_dream_adapter_memory.MemoryAdapterTests.test_watermark_skips_unchanged
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step (bash scripts/gate.sh with the six named tests) gave 'gate ok'. 167 tests ran, 2 skipped. Each named test passed."
---

# Read the `memory/` folder of the repository, at all depths

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/adapters/repository_memory.py`: read each text file below the configured memory directory (default `memory`), at all depths, with `pathsafe.walk_text_files`. Include nested index files and files that Git does not track.
- One file gives one record with trust `shared_memory`. Keep the front matter in the content.
- A missing directory gives coverage `complete` with `found = 0` and the reason `no memory directory`. An empty directory gives `complete` with `found = 0`. These are not failures.
- The watermark is a map from path to content hash. `collect` returns all current records, and marks which records are new or changed against the watermark. It also lists the paths that were deleted.
- Do not impose a format. Do not require front matter.
- The module has the attribute `ADAPTER` (an instance). `dream.adapters.load_adapters()` finds it by the module name.

## Required tests

Write these tests in `tests/test_dream_adapter_memory.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_adapter_memory.MemoryAdapterTests.test_nested_files_found`
- `test_dream_adapter_memory.MemoryAdapterTests.test_missing_directory`
- `test_dream_adapter_memory.MemoryAdapterTests.test_empty_directory`
- `test_dream_adapter_memory.MemoryAdapterTests.test_untracked_file_read`
- `test_dream_adapter_memory.MemoryAdapterTests.test_symlink_outside_not_followed`
- `test_dream_adapter_memory.MemoryAdapterTests.test_watermark_skips_unchanged`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `15-records`: define the normalized record, the coverage report and the adapter interface.
- `16-path-safety`: check paths before any read or write.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- The interface method `collect` returns `(records, coverage, watermark)` with all current records.
- The method `collect_delta` of the adapter returns a `MemoryDelta`. It has the same data, and also `changed` (the locators that are new or changed), `deleted` (the paths that are gone) and `unread` (the paths that the adapter could not read).
- The watermark is JSON text: `{"files": {path: content hash}, "version": 1}`. Use `parse_watermark` to read it.
- A binary file or a symlink is excluded and the coverage stays `complete`. A file that is too large, is not UTF-8 or is not readable gives the coverage `partial`.
