# Goal: dream-v1

## Ralph loop prompt

Use this prompt for each loop iteration. It has no chat history, so keep it complete.

> You work on plan `dream-v1` in this repository. Read `AGENTS.md`, then `plans/archive/dream-v1/goal.md` and `plan.md`.
> Open the step file you were given. Work only in the worktree you were given, on its branch.
> Do only that step. Change only the files in `touches`.
> Use only the Python standard library. Do not install a package. Do not use the network. Do not call a model API.
> Write the tests that the step names, with the exact names. Tests use a temporary directory, never the real home.
> Run the `gate` command. If it fails, find the cause and fix it. Do not weaken or delete the gate or a test of an earlier step.
> When the gate passes, set `status: done` and write `evidence` (command, result, date). Commit.
> If you cannot finish, keep `status: in_progress`, write what remains under "Resume notes" in the step file, and commit.
> If you are blocked, or the step needs a fact that the research records do not have, set `status: blocked` and write the reason. Do not guess.
> Never write secrets or personal data in any file. Write in Simplified Technical English.

## Goal

The repository has a working first version of the `dream` tool. A user installs it one time. In any Git repository, `dream` (Batch API) or `dream-now` (standard API) reads the agent memories, the session history and the `memory/` folder for that repository, sends prepared requests to OpenAI or Anthropic, validates the answers, and writes a report with a patch. The user reviews, approves and applies. The requirements are in `docs/requirements.md`.

## Done when

- `bash scripts/gate.sh` passes on the branch of the plan, and the `tests` and `context` workflows pass on Linux and on Windows.
- `python3 -m dream.demo --out DIR` writes a report, a manifest and a patch from three agent sources and a nested `memory/` folder, with no network call.
- `docs/acceptance.md` has a row with evidence for each of the 14 acceptance criteria, and `tests/test_dream_acceptance.py` passes without a skip.
- The operator records exist: `docs/research/harnesses.md`, `docs/research/providers.md`, `docs/records/live-smoke.md`, `docs/records/harness-check.md` and `docs/records/pilot.md`.
- Each step file has `status: done` and `evidence`.

## Out of scope

- Local model inference of any kind.
- Writes to a native agent memory store. The tool can recommend such a change. It does not make it.
- An automatic scheduler. The documents give examples. The installer does not enable them.
- A change to code, tests, CI or skills of a target repository. These are recommendations only.
- Context from more than one repository in one dream.
- Publication to a package index.
