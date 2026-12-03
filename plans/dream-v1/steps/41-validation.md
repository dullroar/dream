---
id: 41-validation
status: done
depends_on: [15-records, 16-path-safety, 30-contracts, 36-run-engine]
touches:
  - src/dream/validation.py
  - tests/test_dream_validation.py
  - plans/dream-v1/steps/41-validation.md
lane: none
gate: bash scripts/gate.sh test_dream_validation.ValidationTests.test_unknown_evidence_id_rejected test_dream_validation.ValidationTests.test_missing_target_rejected test_dream_validation.ValidationTests.test_path_outside_allowed_paths_is_recommendation_only test_dream_validation.ValidationTests.test_traversal_and_symlink_rejected test_dream_validation.ValidationTests.test_preimage_hash_computed test_dream_validation.ValidationTests.test_patch_applies test_dream_validation.ValidationTests.test_binary_change_rejected test_dream_validation.ValidationTests.test_no_command_from_model_output_is_run test_dream_validation.ValidationTests.test_semantic_uncertainty_is_flagged test_dream_validation.ValidationTests.test_broken_link_flagged
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step (bash scripts/gate.sh with the 10 named tests) passed: 462 tests OK, 2 skipped, each named test OK, gate ok."
---

# Validate the model output against the real repository

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/validation.py`: function `validate_actions(run, actions, snapshot, identity, config)` returns the validated actions and the rejected actions with reasons.
- For each action: each evidence identifier must exist in the snapshot of the run; the target must pass `pathsafe.resolve_inside`; for `modify`, `remove` and `move` the target file must exist; for `add` it must not exist.
- Allowed paths for a change that the tool can apply: the memory directory, and the instruction and document paths in the configuration (`[apply] allowed_paths`, default: the memory directory only, plus `AGENTS.md`, `CLAUDE.md` and `docs/**` when the user adds them). An action for any other path (code, tests, CI, skills) changes to kind `recommend`. The tool never applies a recommendation.
- The tool computes for each action: a stable identifier (a hash of operation, kind, target and content), the SHA-256 of the current target file as the expected preimage hash, and a unified diff with `difflib`. Check that the diff applies to the current content.
- Reject a change that makes a file binary, and a change to a governance file: `controls.toml`, `.github/workflows/**`, hook scripts and test files.
- A claim about a command is checked only with static checks: the script path exists, the script is tracked. The function never runs a command that comes from model output. Test this with a model output that names a command with a side effect.
- Check each relative Markdown link in new content. A link to a missing file is a warning on the action.
- Each validated action has the field `checked` with the list of structural checks that passed, and `semantic_review_needed: true`. The report must not say that validation proves that the content is correct.

## Required tests

Write these tests in `tests/test_dream_validation.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_validation.ValidationTests.test_unknown_evidence_id_rejected`
- `test_dream_validation.ValidationTests.test_missing_target_rejected`
- `test_dream_validation.ValidationTests.test_path_outside_allowed_paths_is_recommendation_only`
- `test_dream_validation.ValidationTests.test_traversal_and_symlink_rejected`
- `test_dream_validation.ValidationTests.test_preimage_hash_computed`
- `test_dream_validation.ValidationTests.test_patch_applies`
- `test_dream_validation.ValidationTests.test_binary_change_rejected`
- `test_dream_validation.ValidationTests.test_no_command_from_model_output_is_run`
- `test_dream_validation.ValidationTests.test_semantic_uncertainty_is_flagged`
- `test_dream_validation.ValidationTests.test_broken_link_flagged`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `15-records`: define the normalized record, the coverage report and the adapter interface.
- `16-path-safety`: check paths before any read or write.
- `30-contracts`: write the versioned prompts and the output schemas.
- `36-run-engine`: track a run and its phases as a state machine that survives a restart.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
