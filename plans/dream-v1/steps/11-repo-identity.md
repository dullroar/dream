---
id: 11-repo-identity
status: done
depends_on: []
touches:
  - src/dream/repo_identity.py
  - tests/test_dream_repo_identity.py
  - plans/dream-v1/steps/11-repo-identity.md
lane: none
gate: bash scripts/gate.sh test_dream_repo_identity.RepoIdentityTests.test_nested_directory test_dream_repo_identity.RepoIdentityTests.test_worktree_and_clone_differ test_dream_repo_identity.RepoIdentityTests.test_no_remote_and_detached_head test_dream_repo_identity.RepoIdentityTests.test_submodule_not_crossed test_dream_repo_identity.RepoIdentityTests.test_not_a_repository
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step (bash scripts/gate.sh with the 5 named tests) printed 'gate ok'. 45 tests ran, 2 skipped, 0 failed. Each named test passed."
---

# Find the Git repository and give it a stable local identity

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/repo_identity.py`: function `resolve(path)` returns a frozen dataclass `RepoIdentity` with: `root` (the work tree), `git_dir`, `common_dir`, `head` (commit hash or empty for a repository with no commit), `branch` (empty when HEAD is detached), `remotes` (name to URL), `clone_id` and `worktree_id`.
- Run `git` with `subprocess` and a list of arguments. Never use a shell. Set `GIT_OPTIONAL_LOCKS=0`.
- `clone_id` is a SHA-256 of the real path of `common_dir`. `worktree_id` is a SHA-256 of the real path of `root`. Two clones of one remote have different `clone_id` values. Two worktrees of one clone have the same `clone_id` and different `worktree_id` values.
- The remote URL is information only. No code uses the remote name or URL to decide that two repositories are the same.
- A path in a submodule resolves to the submodule, and the result has `is_submodule = True`. The function does not look in the parent repository.
- A path that is not in a Git repository raises `UsageError`.
- Tests make repositories in a temporary directory with `git init`. Pass `-c user.name=test -c user.email=test@example.invalid` to each commit.

## Required tests

Write these tests in `tests/test_dream_repo_identity.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_repo_identity.RepoIdentityTests.test_nested_directory`
- `test_dream_repo_identity.RepoIdentityTests.test_worktree_and_clone_differ`
- `test_dream_repo_identity.RepoIdentityTests.test_no_remote_and_detached_head`
- `test_dream_repo_identity.RepoIdentityTests.test_submodule_not_crossed`
- `test_dream_repo_identity.RepoIdentityTests.test_not_a_repository`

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

- `resolve()` removes a password from a remote URL that has a user name and a password before the host. The remote URL is information only.
- `resolve()` asks Git if the work tree is a submodule (`git rev-parse --show-superproject-working-tree`). It keeps only the answer. The result has no data from the parent repository.
- A bare repository and a path inside a `.git` directory have no work tree. They raise `UsageError`.
- The tests ran on Linux only. The Windows run is in CI.
