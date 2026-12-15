---
gist: "Read me when: you declare the full test level of a repository with a short suite, or you read the shared facts of this child plan."
---

# Plan: declare the full level only

This file is the high-level plan. The detail is in `steps/`. Every step is self-contained. Read this file for the shared facts.

## Approach

The suite is short, so the gates stay as they are. The repository gets `test-levels.toml` with the `full` level. The driver then runs acceptance on the frozen plan head and records evidence. This plan adds the file, a parity test and two records.

## Facts

- The runner is in `RALPH_RUNNER`, or `$REPOS_ROOT/ralph-looper`. Check that `lib/levels.py`, `lib/checkpoint.py`, `lib/evidence.py`, `lib/suite_ids.py` and `plans/test-scheduling/pilot/audit.py` exist there. If one is missing, set the step `blocked`.
- Read `RALPH_RUNNER`, `REPOS_ROOT` and `RALPH_WORK` with `env`. Write the literal path in each later command. The agent allowlist can refuse a command that expands a variable, and `ls`, `mkdir` or `cd` outside this worktree. `python3 <literal path>/plans/test-scheduling/pilot/audit.py ...` is allowed. A refused command is not a refused Bash.
- The audit tool reads the committed state. If the repository has `scripts/build_indexes.py`, run it and commit before the audit.
- The driver runs each command of a level with `bash -c`, one command at a time. Write each command so that it stands alone.
- The runner does not skip a `ci_only` command. A command that runs only in hosted CI goes in `ci_only` and not in `commands`.
- Use `<scratch>` and `<runner>` in a record, not a personal path. Write a record with the Write tool if `cp` is refused.
- Take each command from the audit of this repository. Do not copy a command from another repository.

## Steps

| Step | Goal | Depends on |
| --- | --- | --- |
| [f01-audit](./steps/f01-audit.md) | Base commit, CI commands, three run times and equal test IDs. | none |
| [f02-declare](./steps/f02-declare.md) | `test-levels.toml` with `full`, the parity test, the full check on the head and the verdict `fresh`. | f01 |

## Parallelism

None. Use `jobs: 1`. Run `python3 scripts/plan_preflight.py plans/test-levels` before the first run. It must pass.

## Risks

- **The three ID lists differ.** Set `f01-audit` `blocked`. The owner decides.
- **The audit says the suite is not short.** If the median is at least the threshold of the operator, stop. Write the number in "Resume notes". The operator assigns another shape.
