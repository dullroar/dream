---
id: 80-acceptance
status: done
depends_on: [45-incremental, 60-adversarial, 61-isolation, 62-demo, 72-pilot]
touches:
  - docs/acceptance.md
  - docs/README.md
  - README.md
  - plans/archive/dream-v1/steps/80-acceptance.md
lane: none
gate: test -s docs/acceptance.md && grep -q '^## Not proven' docs/acceptance.md && grep -q '^## Unsupported' docs/acceptance.md && bash scripts/gate.sh test_dream_acceptance.AcceptanceRecordTests.test_every_criterion_has_a_row test_dream_acceptance.AcceptanceRecordTests.test_every_row_has_evidence_that_exists
claimed_by: ""
claimed_at: ""
evidence: "record gate and scripts/gate.sh passed 2026-12-04; both acceptance tests and every cited unittest passed"
---

# Write the acceptance record: one row of evidence for each criterion

Read `AGENTS.md` and `plans/archive/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `docs/acceptance.md`: a table with one row for each of the 14 items in the list of section 12 of `docs/requirements.md`, in the order of the list. Name the rows `A01` to `A14`. The format of a row is in the docstring of `tests/test_dream_acceptance.py`.
- For each row, give the tests that prove the item (`test:<name>`) and the operator records that prove the parts that a test cannot prove (`file:<path>`). Run each named test.
- Below the table, write a section `## Not proven` with each part of an item that has no evidence, and a section `## Unsupported` with the agent versions and the memory stores that the tool cannot read. Do not mark a part as complete because an adapter exists.
- If an item has no evidence at all, do not write a weak row. Set the step to `blocked` and name the item.
- Add the file to `docs/README.md`. Change the status line in `README.md`.

## Do not change

- Files outside `touches`. The `gate` command.
- `tests/test_dream_acceptance.py`.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `45-incremental`: advance the watermarks correctly and prove that an unchanged repository costs nothing.
- `60-adversarial`: prove that hostile input cannot cause a transmission or a write.
- `61-isolation`: prove that no data crosses between repositories.
- `62-demo`: build the synthetic demonstration.
- `72-pilot`: run a pilot dream on one repository that is not sensitive.

## Done when

- The gate passes. Each row names evidence that exists.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

The evidence record is complete. It does not accept the release. See Not proven and the pilot record.
