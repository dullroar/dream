---
id: 42-review
status: pending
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
evidence: ""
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

(none)
