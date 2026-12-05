---
id: 70-live-smoke
status: done
depends_on: [03-owner-decisions, 34-provider-openai, 35-provider-anthropic, 40-batch-mode, 62-demo]
touches:
  - docs/records/live-smoke.md
  - plans/archive/dream-v1/steps/70-live-smoke.md
lane: none
gate: test -s docs/records/live-smoke.md && grep -q "^approved-on: 20" docs/records/live-smoke.md && grep -q "^budget-usd: [0-9]" docs/records/live-smoke.md
agent: operator
claimed_by: ""
claimed_at: ""
evidence: "record gate and scripts/gate.sh passed 2026-12-04; both live standard tests completed; review recovered locally; batch not tested at owner direction"
---

# Run one small live test for each provider, with an approved budget

This step spends money and needs credentials. Only the owner can do it.

## Change

- The owner sets a budget for this test and has the API keys in the environment. No agent in the loop has a key.
- For each provider that the owner uses: run `dream-now` and then `dream` (batch) on the demonstration repository from `python3 -m dream.demo`. Collect the batch. Review the report.
- `docs/records/live-smoke.md`: for each provider and mode, write the date, the models, the estimated cost, the actual cost, the result state and each difference between the real API and `docs/research/providers.md`. Write `not tested` with the reason for a provider that the owner does not use. Do not write a key, an account identifier or a batch identifier.
- Add the lines `budget-usd: N` and `approved-on: YYYY-MM-DD`.

## Do not change

- Files outside `touches`. The `gate` command.

## Already done by earlier steps

- `03-owner-decisions`: record the decisions of the owner: provider, models, budget, policy and retention.
- `34-provider-openai`: implement the OpenAI provider.
- `35-provider-anthropic`: implement the Anthropic provider.
- `40-batch-mode`: implement `dream`: submit, status, collect and cancel with the Batch API.
- `62-demo`: build the synthetic demonstration.

## Done when

- The record has a result or `not tested` for each provider and each mode.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

The owner requested standard requests only. The record names the untested batch paths and the review handoff defect.
