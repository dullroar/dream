---
id: 61-isolation
status: blocked
depends_on: [23-adapter-claude-code, 24-adapter-codex, 25-adapter-copilot, 39-immediate-mode]
touches:
  - tests/test_dream_isolation.py
  - plans/dream-v1/steps/61-isolation.md
lane: none
gate: bash scripts/gate.sh test_dream_isolation.IsolationTests.test_two_repositories_with_same_name test_dream_isolation.IsolationTests.test_two_clones_of_one_remote test_dream_isolation.IsolationTests.test_worktree_shares_sessions_of_its_clone_only test_dream_isolation.IsolationTests.test_authorized_repository_does_not_authorize_other test_dream_isolation.IsolationTests.test_no_record_of_other_repository_in_requests
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Prove that no data crosses between repositories

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- Write end-to-end tests with `FakeProvider`, a temporary home and two temporary repositories that have the same directory name in different parent directories, and the same remote URL.
- Put synthetic sessions and memories for both repositories in the stores of all three agents. Run a dream for one repository. Check that no request has content from the other repository.
- Make a second clone and a second worktree, and check the rule from step `11-repo-identity` and the adapter steps.
- This step changes tests only. If a test finds a defect, set the step to `blocked` and name the module and the defect.

## Required tests

Write these tests in `tests/test_dream_isolation.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_isolation.IsolationTests.test_two_repositories_with_same_name`
- `test_dream_isolation.IsolationTests.test_two_clones_of_one_remote`
- `test_dream_isolation.IsolationTests.test_worktree_shares_sessions_of_its_clone_only`
- `test_dream_isolation.IsolationTests.test_authorized_repository_does_not_authorize_other`
- `test_dream_isolation.IsolationTests.test_no_record_of_other_repository_in_requests`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `23-adapter-claude-code`: read the Claude Code memories and sessions of one repository.
- `24-adapter-codex`: read the Codex memories and sessions of one repository.
- `25-adapter-copilot`: read the GitHub Copilot memories and sessions of one repository.
- `39-immediate-mode`: implement `dream-now`: the full pipeline with standard requests.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
