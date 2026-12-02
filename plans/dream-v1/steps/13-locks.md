---
id: 13-locks
status: done
depends_on: []
touches:
  - src/dream/locks.py
  - tests/test_dream_locks.py
  - plans/dream-v1/steps/13-locks.md
lane: none
gate: bash scripts/gate.sh test_dream_locks.LockTests.test_second_holder_fails test_dream_locks.LockTests.test_released_after_exit test_dream_locks.LockTests.test_different_repositories_do_not_block
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: `bash scripts/gate.sh test_dream_locks.LockTests.test_second_holder_fails test_dream_locks.LockTests.test_released_after_exit test_dream_locks.LockTests.test_different_repositories_do_not_block` passed on Linux: 84 tests OK (2 skipped), the 3 named tests OK, gate ok. The Windows branch (msvcrt) did not run locally."
---

# Give one lock for each repository and one lock for collection

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/locks.py`: context manager `repo_lock(clone_id)` and context manager `collect_lock()`. The lock files are in `state_dir()/locks/`.
- Use `fcntl.flock` on POSIX and `msvcrt.locking` on Windows. Choose with `os.name`. Do not wait: if another process holds the lock, raise `LockedError` at once.
- The operating system releases the lock when the process stops. Do not use a lock file whose existence is the lock.
- Test the second holder with a child process (`subprocess` and `sys.executable`).

## Required tests

Write these tests in `tests/test_dream_locks.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_locks.LockTests.test_second_holder_fails`
- `test_dream_locks.LockTests.test_released_after_exit`
- `test_dream_locks.LockTests.test_different_repositories_do_not_block`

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
