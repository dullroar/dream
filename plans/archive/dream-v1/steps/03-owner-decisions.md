---
id: 03-owner-decisions
status: done
depends_on: [02-research-providers]
touches:
  - plans/archive/dream-v1/records/decisions.md
  - plans/archive/dream-v1/steps/03-owner-decisions.md
lane: none
gate: grep -q "^approved-on: 20" plans/archive/dream-v1/records/decisions.md && ! grep -q "^answer: *$" plans/archive/dream-v1/records/decisions.md
agent: operator
claimed_by: "owner"
claimed_at: ""
evidence: "gate passed 2026-12-02; the owner filled the answers and told the session to proceed; the session wrote the approved-on line and the resolved values"
---

# Record the decisions of the owner: provider, models, budget, policy and retention

Only the owner can do this step. Do not write a secret or an account identifier in the record.

## Change

- `plans/archive/dream-v1/records/decisions.md`: the owner answers each question in the file. Each question has a recommendation.
- When all answers are present, the owner adds the line `approved-on: YYYY-MM-DD`.

## Do not change

- Files outside `touches`. The `gate` command.

## Already done by earlier steps

- `02-research-providers`: verify the OpenAI and Anthropic API facts: batch, limits, retention and prices.

## Done when

- Each `answer:` line has a value. The `approved-on:` line is present.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
