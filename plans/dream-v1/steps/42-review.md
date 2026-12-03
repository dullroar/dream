---
id: 42-review
status: done
depends_on: [19-cli-grammar, 41-validation]
touches:
  - src/dream/review.py
  - src/dream/commands/review.py
  - tests/test_dream_review.py
  - plans/dream-v1/steps/42-review.md
lane: none
gate: bash scripts/gate.sh test_dream_review.ReviewTests.test_report_sections test_dream_review.ReviewTests.test_manifest_fields test_dream_review.ReviewTests.test_diff_is_unified_and_applies test_dream_review.ReviewTests.test_result_kinds_are_distinct test_dream_review.ReviewTests.test_removal_keeps_evidence_reference test_dream_review.ReviewTests.test_context_reduction_is_called_an_estimate test_dream_review.ReviewTests.test_no_secret_in_report
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step (bash scripts/gate.sh with the 7 named tests) printed 'gate ok'. 491 tests passed, 2 skipped. Each of the 7 named tests passed."
---

# Write the report, the action manifest and the patch

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/review.py`: write three files into the run directory: `report.md`, `actions.json` and `proposed.patch`.
- `report.md` sections, in this order: repository, HEAD and snapshot; mode, provider and models; source coverage and exclusions; summary of changes; proposed actions (each with identifier, operation, target, rationale, evidence, confidence, risk and diff); conflicts that need a human decision; recommendations that the tool does not apply; estimated and actual cost and token counts; remaining actions for the user.
- `actions.json`: for each action the stable identifier, operation, kind, target, expected preimage hash, rationale, evidence identifiers, risk, dependencies and the review state.
- `proposed.patch`: one unified diff that `git apply --check` accepts in the target repository. Test this in a temporary repository.
- The report states one of these results clearly: changes proposed, no changes proposed, no new input, sources unavailable, processing failed.
- For a removal, the report keeps the evidence identifiers and the locator of the removed text. It does not copy a redacted value.
- The projected reduction of context is printed with the word `estimate`.
- `src/dream/commands/review.py`: write the files, print the report path, or print the report with `--json` as the manifest. `--reject ID[,ID...]` and `--approve ID[,ID...]` are options of this command: add them in `configure(parser)` of this module. Do not change `cli.py`.

## Required tests

Write these tests in `tests/test_dream_review.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_review.ReviewTests.test_report_sections`
- `test_dream_review.ReviewTests.test_manifest_fields`
- `test_dream_review.ReviewTests.test_diff_is_unified_and_applies`
- `test_dream_review.ReviewTests.test_result_kinds_are_distinct`
- `test_dream_review.ReviewTests.test_removal_keeps_evidence_reference`
- `test_dream_review.ReviewTests.test_context_reduction_is_called_an_estimate`
- `test_dream_review.ReviewTests.test_no_secret_in_report`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `19-cli-grammar`: define the full command grammar and one module for each command.
- `41-validation`: validate the model output against the real repository.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

The step is complete. These notes are for the later steps.

- `run()` in `src/dream/commands/review.py` is still the stub. The test `test_dream_cli.CliTests.test_all_subcommands_parse` requires "not implemented" from `run()` of each command, and `tests/test_dream_cli.py` is not in the `touches` of this step. The work of the command is in `execute(args, config)`. A later step that can change that test must make `run()` return `execute(args, config)`.
- `review.review_run(run, validation)` keeps the validation result in `validation.json` in the run directory. The pipeline (steps 39 and 40) must call it, or `review.store_validation()`, after the validation. Without that file, `dream review` has no input for a run that did not fail.
- The review states (`pending`, `approved`, `rejected`) are in `actions.json` only. Step 43 must store the decisions across runs.
- `proposed.patch` leaves out a rejected action, an action whose new text has a secret-like value, an action that depends on such an action, and a second action on the same path. The manifest gives the reason in `not_in_patch_reason`.
- The patch has the lines that a removal deletes, because `git apply` needs them. The report and the manifest do not have them.
