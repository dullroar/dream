---
id: 21-adapter-git
status: done
depends_on: [11-repo-identity, 15-records]
touches:
  - src/dream/adapters/git_history.py
  - tests/test_dream_adapter_git.py
  - plans/dream-v1/steps/21-adapter-git.md
lane: none
gate: bash scripts/gate.sh test_dream_adapter_git.GitAdapterTests.test_changes_since_watermark test_dream_adapter_git.GitAdapterTests.test_rename_and_delete_reported test_dream_adapter_git.GitAdapterTests.test_repository_with_no_commit test_dream_adapter_git.GitAdapterTests.test_commit_limit
claimed_by: ""
claimed_at: ""
evidence: "bash scripts/gate.sh test_dream_adapter_git.GitAdapterTests.test_changes_since_watermark test_dream_adapter_git.GitAdapterTests.test_rename_and_delete_reported test_dream_adapter_git.GitAdapterTests.test_repository_with_no_commit test_dream_adapter_git.GitAdapterTests.test_commit_limit -> gate ok (165 tests, 2 skipped; the 4 named tests pass), 2026-12-02"
---

# Read the Git history since the last dream

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/adapters/git_history.py`: the watermark is a commit hash. Read the commits from the watermark to HEAD with `git log --name-status -M` (list arguments, no shell). With no watermark, read the last N commits (a limit from the configuration).
- One commit gives one record with trust `implementation`: the hash, the date, the subject and the list of added, changed, renamed and deleted paths. Do not include the author name or the author email.
- Give a function `deleted_and_renamed(records)` that returns the paths that no longer exist. Later steps use it to find stale references.
- If the watermark commit does not exist (a history rewrite), return coverage `partial` with a reason and read the last N commits.
- A repository with no commit gives `complete` with `found = 0`.
- The module has the attribute `ADAPTER` (an instance). `dream.adapters.load_adapters()` finds it by the module name.

## Required tests

Write these tests in `tests/test_dream_adapter_git.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_adapter_git.GitAdapterTests.test_changes_since_watermark`
- `test_dream_adapter_git.GitAdapterTests.test_rename_and_delete_reported`
- `test_dream_adapter_git.GitAdapterTests.test_repository_with_no_commit`
- `test_dream_adapter_git.GitAdapterTests.test_commit_limit`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `11-repo-identity`: find the Git repository and give it a stable local identity.
- `15-records`: define the normalized record, the coverage report and the adapter interface.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- The configuration has no key for the commit limit, and `src/dream/config.py` is not in the `touches` of this step. The adapter reads `limits.max_git_commits` if the configuration has it. If not, it uses the default of 200 commits. A later step can add the key `max_git_commits` to the `Limits` class in `config.py`. No change to the adapter is necessary.
- The content of a record is JSON text with the keys `commit`, `date`, `subject`, `added`, `changed`, `renamed` and `deleted`. The records are in the order from the oldest commit to the newest commit. `deleted_and_renamed(records)` needs this order.
- With no watermark, the commits that are older than the limit are counted in `excluded` and the status is `complete`. With a watermark and more commits than the limit, the status is `partial`.
- A watermark that exists but is not in the history of HEAD is treated as a history rewrite, the same as a watermark that does not exist.
