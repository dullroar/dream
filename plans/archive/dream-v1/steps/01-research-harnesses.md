---
id: 01-research-harnesses
status: done
depends_on: []
touches:
  - docs/research/harnesses.md
  - plans/archive/dream-v1/steps/01-research-harnesses.md
lane: none
gate: test -s docs/research/harnesses.md && grep -q "^verified-on: 20" docs/research/harnesses.md && ! grep -q "^- .*:$" docs/research/harnesses.md
agent: operator
claimed_by: "operator session (network access)"
claimed_at: ""
evidence: "gate passed 2026-12-02; record docs/research/harnesses.md has verified-on 2026-12-02"
---

# Verify how the three coding agents store skills, memories and sessions

This step needs the network and the installed agents. A loop agent has no network, so this is an `operator` step. The operator can be the owner, or an agent session that the owner starts with network access.

## Change

- `docs/research/harnesses.md`: answer each item in the file. Read the current official documentation of Claude Code, Codex and GitHub Copilot. Look at the installed versions. Give the source of each fact.
- Give one short synthetic example for each store that an adapter must parse. Invent the content. Keep the real field names.
- Write `unknown` or `not accessible` where that is true. The Copilot server-side memory is a known case.
- When the record is complete, add the line `verified-on: YYYY-MM-DD`.

## Do not change

- Files outside `touches`. The `gate` command.

## Already done by earlier steps

- The repository skeleton: `src/dream/errors.py`, `src/dream/userdirs.py`, `src/dream/adapters/__init__.py`, `scripts/gate.sh`.

## Done when

- Each item in the record has an answer and a source. No item line ends with an empty answer. The `verified-on:` line is present.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
