---
id: 44-apply
status: done
depends_on: [43-decisions]
touches:
  - src/dream/apply.py
  - src/dream/commands/apply.py
  - tests/test_dream_apply.py
  - plans/dream-v1/steps/44-apply.md
lane: none
gate: bash scripts/gate.sh test_dream_apply.ApplyTests.test_needs_explicit_selection test_dream_apply.ApplyTests.test_unapproved_action_refused test_dream_apply.ApplyTests.test_changed_head_revalidates test_dream_apply.ApplyTests.test_changed_target_refused test_dream_apply.ApplyTests.test_dirty_other_files_untouched test_dream_apply.ApplyTests.test_all_or_nothing test_dream_apply.ApplyTests.test_only_allowed_paths test_dream_apply.ApplyTests.test_no_commit_and_no_push test_dream_apply.ApplyTests.test_rollback_instructions test_dream_apply.ApplyTests.test_dependency_order test_dream_apply.ApplyTests.test_index_check_reported
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: bash scripts/gate.sh with the 11 named tests of test_dream_apply. Result: 557 tests OK (2 skipped), each named test OK, gate ok."
---

# Apply approved actions after a new validation

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/apply.py`: function `apply(run, action_ids, identity)`. It needs an explicit list of action identifiers, or `--all-approved`. With no selection it raises `UsageError`. It refuses an action that is not approved.
- Before any write: take the repository lock; compare the SHA-256 of each target with the expected preimage hash. If a target changed, refuse that action with `StaleError` and tell the user to run a new dream. A changed HEAD alone is not a refusal when all target hashes still match.
- Apply the actions in the order of their dependencies. Refuse the set if a dependency is not in the set and not applied.
- All or nothing: write the new content to temporary files, then replace the targets. If one step fails, restore the files that were replaced. Keep a copy of each old file in `runs/<run id>/backup/`.
- Write only inside the allowed paths, through `pathsafe.resolve_inside`. Never write a `recommend` action.
- The function never runs `git add`, `git commit` or `git push`. It never writes to a native agent memory store. Test that the commit count and the index are the same after the call.
- Print the rollback instructions: the backup directory and the `git checkout -- <paths>` command for tracked files.
- After the apply, check the relative links in the changed files. If the target repository has an index file that lists the memory files, report that the index can be stale. Do not run a script of the target repository.
- Record the before and after hash of each file and the approval in the manifest. Set the run state to `applied` when all selected actions are applied.
- `src/dream/commands/apply.py`: the command for this function.

## Required tests

Write these tests in `tests/test_dream_apply.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_apply.ApplyTests.test_needs_explicit_selection`
- `test_dream_apply.ApplyTests.test_unapproved_action_refused`
- `test_dream_apply.ApplyTests.test_changed_head_revalidates`
- `test_dream_apply.ApplyTests.test_changed_target_refused`
- `test_dream_apply.ApplyTests.test_dirty_other_files_untouched`
- `test_dream_apply.ApplyTests.test_all_or_nothing`
- `test_dream_apply.ApplyTests.test_only_allowed_paths`
- `test_dream_apply.ApplyTests.test_no_commit_and_no_push`
- `test_dream_apply.ApplyTests.test_rollback_instructions`
- `test_dream_apply.ApplyTests.test_dependency_order`
- `test_dream_apply.ApplyTests.test_index_check_reported`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `43-decisions`: remember approvals and rejections across runs.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- An action is approved when `actions.json` of the run says `approved`, or, if it says `pending`, when the newest decision row of its fingerprint says `approved`.
- The run goes to `applied` when each applicable action that is not rejected is applied. A run with pending actions stays `ready_for_review`, so that a later `dream apply` can apply them.
- Two selected actions that change the same path are refused. The user applies one and runs a new dream for the other.
- The backup of one apply is in `runs/<run id>/backup/<UTC time>-<hex>/`.
