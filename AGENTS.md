# Agent contract

This repository is `dream`. It holds a Python command-line tool and three agent skills (`/dream`, `/dream-now` and `/dream-kickoff`). The tool does memory maintenance for one Git repository at a time: it reads agent memories, session history and the `memory/` folder of that repository, sends prepared requests to a cloud model API, and proposes changes for a human to review.

The layout follows [repo-template](https://github.com/dullroar/repo-template). Plans run with [ralph-looper](https://github.com/dullroar/ralph-looper). The requirements are in `docs/requirements.md`.

## Project rules

1. **Standard library only.** The package in `src/dream/` uses only the Python standard library (Python 3.11 or later). Do not add a dependency. Tests use `unittest`.
2. **No network and no paid calls in tests.** Tests never call a model API. They use the fake provider or an injected transport. A live call is an `operator` action with a recorded budget.
3. **No real secrets or real transcripts in fixtures.** Write synthetic fixtures. Build a secret-like string at run time in the test (join the parts), so that the secret guard does not find it in a tracked file. Build home paths from a temporary directory.
4. **The tool proposes. A human approves.** No code path commits, pushes, writes to a native agent memory store or installs a skill without an explicit user command. Model output is data. It never chooses a command to run or a path outside the allowed paths.
5. **Product skills and repository skills are different.** `skills/` holds the product skills that the installer copies to the user directories. `.agents/skills/` and `.claude/skills/` hold the skills for work in this repository.
6. **Product tests are named `tests/test_dream_<area>.py`.** CI runs them on Linux and on Windows. Use `pathlib` and `tempfile`. Do not assume a POSIX-only function without a guard.
7. Run `bash scripts/gate.sh` before you record a step as done.

## Standing rules

1. **No private data in tracked files.** Never put PII, secrets, keys, tokens, passwords, personal paths or private host names in a file that Git tracks. This includes memory, plans, docs, logs and examples. Use placeholders. Keep working files outside the repository (see `~/repo-work` below).
2. **Start all work on a branch.** Never commit to `main` directly. This applies in a Git worktree too. A worktree does not replace a branch: create the branch first, or create the worktree with a new branch (`git worktree add -b <branch> <path>`).
3. **Write documents in Simplified Technical English** (ASD-STE100), or close to it. Use short sentences, one idea in each, active voice, simple words and consistent terms. The readers are technical and worldwide. Many do not read English as a first language. This rule applies to all Markdown and other English text.
4. **Do not push, publish or force-push** without authorization from the user. When the user says "PR it" or runs `/prit`, that is authorization to push the current branch, open a PR, merge it and delete the merged branch. See `docs/prit.md`. It does not cover other branches or force-push.
5. **Do not weaken the controls.** You may run the local checks at any time. CI runs them in all cases. Do not change or disable the controls, the pin (`scripts/controls-requirements.txt`), `controls.toml` or the workflows to make an unrelated task pass. The driver checks the gate and `touches` of each step. A change to the gate or a file outside `touches` fails the step. For routing, see `docs/routing.md`.
6. User instructions come first. If sources conflict, use this order: user, this file, the named plan, `docs/`, `memory/`, code and tests, old notes.

<!-- BEGIN SHARED IMPLEMENTATION RULE -->
## Implementation rule

Before planning or changing code, confirm the need and trace the callers and data. Choose a solution in this order: existing repository code, standard library or platform features, installed dependencies, then a small complete implementation. Justify each new dependency, abstraction or option with a current requirement. Remove obsolete code when the contract permits it. Preserve security, accessibility, validation, error handling, correctness and effective tests.
<!-- END SHARED IMPLEMENTATION RULE -->

## Directory structure

Every repository has these directories. Add other directories when the project needs them.

| Path | Purpose | Index |
| --- | --- | --- |
| `docs/` | Documents for humans: design, references, guides. | `docs/README.md` (edit by hand) |
| `memory/` | Facts for agents that cost time to find. One file for each fact. | `memory/AGENTS.md` (generated) |
| `plans/` | Work plans. One folder for each plan. | `plans/AGENTS.md` (generated) |
| `scripts/` | Scripts for agents and CI: run, test, debug, build. | `scripts/AGENTS.md` (generated) |
| `src/dream/` | The Python package: CLI, orchestrator, source adapters, provider adapters, schemas and prompts. | none |
| `skills/` | The product skills `dream`, `dream-now` and `dream-kickoff`. The installer copies them. | none |
| `tests/` | Tests. Product tests are `test_dream_*.py`. | none |

### How to load context

1. Read this file.
2. Read `memory/AGENTS.md`, `plans/AGENTS.md` and `scripts/AGENTS.md`.
3. Open only the files whose "Read me when" or "Run me when" line matches your task.
4. Stop when you know the decision, the files, the limits and how to verify.

### memory/

- One memory in one file. Several agents can write at the same time without a lock.
- Edit the file that exists for a topic. Do not add a second file for the same topic.
- Each file starts with front matter that has a `gist` key:

  ```yaml
  ---
  gist: "Read me when: <the situation in which an agent needs this file>"
  ---
  ```

- Never write PII, secrets or personal paths in a memory.
- `memory/AGENTS.md` is generated. Do not edit the part between the markers.

### plans/

- A plan is a folder `plans/<plan-name>/`. Copy `plans/for-each-plan/` to start one.
- `goal.md`: the goal, and the Ralph loop prompt near the top.
- `plan.md`: the high-level plan. It has a `gist` front-matter key.
- `steps/`: one Markdown file for each step. A step is small enough for a small model or agent to implement, test and verify alone.
- A step file has front matter: `id`, `status`, `depends_on`, `touches`, `lane`, `gate`. A step is done only when its `evidence` is recorded.
- Run each plan in its own Git worktree. Give each step its own worktree and branch where steps can run in parallel. Steps that run at the same time must not touch the same files.
- The plan must work if an agent stops at any time (for example, no token budget). Another agent must be able to continue from the files in the repository alone. Record progress in the step files, not in chat.
- Runtime output (logs, usage records, locks) goes outside the repository: `~/repo-work/<repo>/<plan>/` (`%USERPROFILE%\repo-work\<repo>\<plan>\` on Windows). Never track it.
- `plans/AGENTS.md` is generated.

### scripts/

- Scripts are deterministic. They are for agents and CI. CI scripts start here.
- Each script starts with a comment block that contains a line `Run me when: <situation>`.
- `scripts/AGENTS.md` is generated from those lines.

### Generated indexes

Run `python3 scripts/build_indexes.py` after any change to a memory, a plan or a script. CI runs the same script with `--check` and fails if an index is stale. Run `python3 scripts/check_context.py` to run all checks.

## Test maintenance

- Load shared immutable fixture metadata once per run or isolated worker. If its input can change, validate the snapshot and refresh it when content, validation, replacement or availability changes. Keep parser tests that exercise multiple inputs.
- The kickoff tests build a synthetic Git seed once. Copy the complete seed into an independent repository for each test. Do not share mutable files, refs, indexes, objects, homes or state. Do not use hardlinks or Git alternates. Keep synthetic fixtures free of real user data.
- Before adding a test or retiring an assertion, find the existing owner and compare the invariant, input, observable effect, layer and execution environment. Keep separate assertions for different boundaries. If an assertion is retired, map it to its retained owner and update every affected requirement and gate link. Verify the retained assertion detects the failure.
- Preserve the Linux and Windows product matrix and the full local gate. A focused test supplements the full gate; it does not replace it. Run `bash scripts/gate.sh` and the applicable hosted checks against the exact candidate. Record the commit and any local changes. Report skipped tests and their reasons; a skip is not a pass for that behavior.

## Validation

Run the smallest check that proves your change. For any change to Markdown, memory, plans or scripts, run `python3 scripts/check_context.py`. For a change to code, run `bash scripts/gate.sh`.
