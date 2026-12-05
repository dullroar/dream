---
id: 71-harness-check
status: done
depends_on: [52-installer, 50-doctor]
touches:
  - docs/records/harness-check.md
  - plans/archive/dream-v1/steps/71-harness-check.md
lane: none
gate: test -s docs/records/harness-check.md && grep -q "^approved-on: 20" docs/records/harness-check.md && grep -qi "claude" docs/records/harness-check.md && grep -qi "codex" docs/records/harness-check.md && grep -qi "copilot" docs/records/harness-check.md
agent: operator
claimed_by: ""
claimed_at: ""
evidence: "record gate and scripts/gate.sh passed 2026-12-04; installed doctor passed 26 checks; both skills ran in all three locations for each harness; target status stayed clean"
---

# Install the tool and start both skills in each agent, in two repositories

This step needs the installed agents and the real home directory. A loop agent must not write to the real home. Only the owner can do it.

## Change

- Run `bash scripts/install.sh`. Run `dream doctor`.
- In two repositories that are not related, and in a nested directory of one of them: start the skill for `dream --dry-run` in Claude Code, in Codex and in Copilot, and run `dream --dry-run` in a shell. Use the syntax of each agent.
- Check with `git status` that the installation and the dry runs changed no file in the two repositories.
- `docs/records/harness-check.md`: a table with one row for each agent and the shell: the version, the syntax used, the result, and each problem. Write `not supported` with the reason where an agent cannot start the skill. Do not write a personal path.
- Add the line `approved-on: YYYY-MM-DD`.

## Do not change

- Files outside `touches`. The `gate` command.

## Already done by earlier steps

- `52-installer`: write the installer and the uninstaller.
- `50-doctor`: implement `dream doctor`.

## Done when

- The record has one row for each agent and for the shell.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

The Copilot check needed the shell executable-prefix permission in prompt mode. See the record for the syntax.
