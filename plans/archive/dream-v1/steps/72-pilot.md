---
id: 72-pilot
status: done
depends_on: [53-user-docs, 70-live-smoke, 71-harness-check]
touches:
  - docs/records/pilot.md
  - plans/archive/dream-v1/steps/72-pilot.md
lane: none
gate: test -s docs/records/pilot.md && grep -q "^approved-on: 20" docs/records/pilot.md
agent: operator
claimed_by: ""
claimed_at: ""
evidence: "record gate and scripts/gate.sh passed 2026-12-04; the live standard run completed; the owner rejected the sole proposal; the unchanged rerun sent zero requests"
---

# Run a pilot dream on one repository that is not sensitive

This step judges the quality of real model output. A human does that. Only the owner can do it.

## Change

- The owner chooses one public or personal repository that has a `memory/` folder and agent history. The owner authorizes it with `dream authorize`.
- Run `dream --dry-run`, then `dream`, `dream collect`, `dream review`. Read each proposed action. Approve or reject each one. Apply the approved actions on a branch of that repository.
- Run `dream` again with no change and confirm that it makes no model call.
- `docs/records/pilot.md`: the coverage of each source, the count of actions by operation, the count approved and rejected with the main reasons, the estimated and actual cost, the quality problems, the measured limits and the work that remains. Do not name a private repository. Do not copy memory content.
- Add the line `approved-on: YYYY-MM-DD`.

## Do not change

- Files outside `touches`. The `gate` command.

## Already done by earlier steps

- `53-user-docs`: write the user documents and the sample configuration.
- `70-live-smoke`: run one small live test for each provider, with an approved budget.
- `71-harness-check`: install the tool and start both skills in each agent, in two repositories.

## Done when

- The record is complete and has the `approved-on:` line.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

There was no approved action to apply. Review needed local recovery. The pilot is complete as a measurement. It did not establish release quality.
