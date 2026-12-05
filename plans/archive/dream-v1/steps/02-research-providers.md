---
id: 02-research-providers
status: done
depends_on: []
touches:
  - docs/research/providers.md
  - plans/archive/dream-v1/steps/02-research-providers.md
lane: none
gate: test -s docs/research/providers.md && grep -q "^verified-on: 20" docs/research/providers.md && grep -q "^## OpenAI" docs/research/providers.md && grep -q "^## Anthropic" docs/research/providers.md
agent: operator
claimed_by: "operator session (network access)"
claimed_at: ""
evidence: "gate passed 2026-12-02; record docs/research/providers.md has verified-on 2026-12-02"
---

# Verify the OpenAI and Anthropic API facts: batch, limits, retention and prices

This step needs the network. A loop agent has no network, so this is an `operator` step. The operator can be the owner, or an agent session that the owner starts with network access.

## Change

- `docs/research/providers.md`: add the sections `## OpenAI` and `## Anthropic`. Answer each item for each provider from the current official documentation. Give the URL and the date of each fact.
- Give exact model identifiers and prices. State the batch discount as the documentation states it. Do not assume 50 percent.
- Answer the item in `## Decision input`.
- When the record is complete, add the line `verified-on: YYYY-MM-DD`.

## Do not change

- Files outside `touches`. The `gate` command.

## Already done by earlier steps

- The repository skeleton: `src/dream/errors.py`, `src/dream/userdirs.py`, `src/dream/adapters/__init__.py`, `scripts/gate.sh`.

## Done when

- Both provider sections are complete. The `verified-on:` line is present.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
