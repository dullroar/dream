---
id: 16-path-safety
status: done
depends_on: []
touches:
  - src/dream/pathsafe.py
  - tests/test_dream_pathsafe.py
  - plans/dream-v1/steps/16-path-safety.md
lane: none
gate: bash scripts/gate.sh test_dream_pathsafe.PathSafeTests.test_symlink_escape_rejected test_dream_pathsafe.PathSafeTests.test_traversal_rejected test_dream_pathsafe.PathSafeTests.test_binary_file_skipped test_dream_pathsafe.PathSafeTests.test_ignored_and_vendor_skipped test_dream_pathsafe.PathSafeTests.test_absolute_path_rejected
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step passed on Linux (93 tests OK, 2 skipped that are not in this step; the 5 named tests OK; gate ok)."
---

# Check paths before any read or write

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/pathsafe.py`: function `resolve_inside(root, relative)` returns the real path, or raises `DreamError` when the path is absolute, has a `..` part, or resolves outside `root` through a symlink.
- Function `is_text_file(path, limit_bytes)`: false for a file with a NUL byte in the first 8192 bytes, and for a file larger than the limit.
- Function `is_skipped_dir(name)`: true for `.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `dist`, `build`, `vendor`, `.tox`, `.mypy_cache`.
- Function `walk_text_files(root, subdir)`: yield the safe text files below `subdir`, in sorted order. Do not follow a symlink to a directory. Skip a symlink to a file outside `root`. Return the skipped paths with a reason, so that the caller can count the exclusions.
- Skip the symlink tests on a platform where `os.symlink` is not permitted.

## Required tests

Write these tests in `tests/test_dream_pathsafe.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_pathsafe.PathSafeTests.test_symlink_escape_rejected`
- `test_dream_pathsafe.PathSafeTests.test_traversal_rejected`
- `test_dream_pathsafe.PathSafeTests.test_binary_file_skipped`
- `test_dream_pathsafe.PathSafeTests.test_ignored_and_vendor_skipped`
- `test_dream_pathsafe.PathSafeTests.test_absolute_path_rejected`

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

## Notes for later steps

- `walk_text_files(root, subdir, limit_bytes, skipped)` is a generator. Give a list as `skipped`. The function adds a `Skipped(path, reason)` entry for each excluded path. The list is complete when the iteration ends.
- The symlink tests ran on Linux. The Windows result comes from CI.
