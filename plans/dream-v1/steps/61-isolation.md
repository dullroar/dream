---
id: 61-isolation
status: done
depends_on: [23-adapter-claude-code, 24-adapter-codex, 25-adapter-copilot, 39-immediate-mode]
touches:
  - tests/test_dream_isolation.py
  - plans/dream-v1/steps/61-isolation.md
lane: none
gate: bash scripts/gate.sh test_dream_isolation.IsolationTests.test_two_repositories_with_same_name test_dream_isolation.IsolationTests.test_two_clones_of_one_remote test_dream_isolation.IsolationTests.test_worktree_shares_sessions_of_its_clone_only test_dream_isolation.IsolationTests.test_authorized_repository_does_not_authorize_other test_dream_isolation.IsolationTests.test_no_record_of_other_repository_in_requests
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: gate command from this file passed (gate ok). Full suite 601 tests OK (2 skipped); the five named isolation tests OK; check_plan.py ok."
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

2026-12-03: The tests are written in `tests/test_dream_isolation.py`. The five required tests pass. The full unittest suite passes (588 tests). The tests found no defect: no data crossed between the repositories.

Blocked: the gate fails in `scripts/check_context.py`, line `FAIL check_plan.py`. The cause is not in this step. The check `plans.graph.touch-overlap` finds that steps `53-user-docs` and `62-demo` are both ready (all their dependencies are done) and both touch `docs/README.md`. The failure occurs without the change of this step. This step cannot change those step files, because they are outside its `touches`.

To continue: the operator must remove the overlap. For example, add `62-demo` to `depends_on` of `53-user-docs` (or the reverse), or give both steps the same serial lane. Then run the gate again. If it passes, set `status: done` and fill `evidence`. No other work remains.

2026-12-03 (second run): The gate ran again. The result is the same. All tests pass (588 in the suite, and the five named tests). Only `check_plan.py` fails. Steps `53-user-docs` and `62-demo` still both have `lane: none`, both touch `docs/README.md`, and neither depends on the other. The step stays blocked until the operator removes the overlap.

2026-12-03 (third run): The gate ran again. The result is the same: all tests pass, and only `check_plan.py` fails. The step files of `53-user-docs` and `62-demo` have no change on `main` since the plan was added, so the overlap is still there. The step stays blocked until the operator removes the overlap.

2026-12-03 (fourth run): The step was reopened on the current plan branch. The overlap is removed. The gate passes. The step is done.
