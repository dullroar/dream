# dream

Review what coding agents remember, what the documentation promises and what the repository does. Work on one Git repository at a time.

**Status: pre-release, pilot complete.** The standard provider calls and harness checks ran. The first pilot did not produce an accepted proposal. The kickoff follow-up fixed the review handoff and improved evidence in the requests. Live batch is not verified. See the [acceptance record](./docs/acceptance.md) and the [install guide](./docs/install.md).

`dream` is a Python command-line tool with three agent skills. You install it one time for your user. Then you run it in any Git repository. It needs no change to that repository.

- In Codex, `$dream` uses the current agent for a review. Prefer Astra at High effort for decisions about shared knowledge. Request a batch explicitly to use the CLI.
- The shell command `dream` sends prepared requests to a cloud Batch API. Collect the result later.
- `/dream-now` (shell: `dream-now`): do the same work immediately with standard API requests.

The tool reads the memories and session history of Claude Code, Codex and GitHub Copilot for the repository, the `memory/` folder of the repository, the Git history and the documents. It proposes changes: remember, forget, consolidate, reconcile, promote and more. It writes a report and a patch. A human reviews and approves. The tool never applies a change without an explicit command.

The skills also compare claims with current code, tests and the live GitHub About description when available. Ask for a **local-only dream** to use the coding agent without a Dream API run or a remote lookup. A scheduled CLI run has no host lookup or source code audit.

For parallel reviews, give each agent a separate repository or topic. Check which files produce a generated README or AGENTS index. One owner rebuilds each index after the topic edits and checks the diff.

By default, apply can change Markdown memory. You can [allow exact documents](docs/configuration.md#apply) for reviewed corrections, including `AGENTS.md`. A code issue can lead to a [draft plan](docs/review-and-rollback.md#draft-plans) in the report. Dream does not implement or run the plan.

For a repository-wide review before a new project, use the [kickoff skill](docs/kickoff.md). With permission it can leave memory and documentation fixes in a draft PR without merging.

## Principles

1. Memory is portable; agents are interchangeable.
2. The repository owns its shared knowledge.
3. Forgetting is as important as remembering.
4. Context is a finite and costly resource.
5. Memories require provenance.
6. Evidence supersedes recollection.
7. Deterministic processes manage nondeterministic processes.
8. Dreaming proposes; governance disposes.
9. No change, no compute.
10. A successful dream makes subsequent work cheaper, faster and more reliable.

## Layout

| Path | Purpose |
| --- | --- |
| [AGENTS.md](./AGENTS.md) | Rules for agents. `CLAUDE.md` points to it. |
| [docs/](./docs/README.md) | Documents for humans. Start with [requirements.md](./docs/requirements.md). |
| [memory/](./memory/AGENTS.md) | Facts for agents. One file for each fact. |
| [plans/](./plans/AGENTS.md) | Work plans, run by agents. The build plan is [dream-v1](./plans/archive/dream-v1/plan.md). |
| [scripts/](./scripts/AGENTS.md) | Scripts for agents and CI. |
| `src/dream/` | The Python package. |
| `skills/` | The product skills `dream`, `dream-now` and `dream-kickoff`. |
| `tests/` | Tests. |
| `Dockerfile` | Ubuntu environment for the project. |

## Checks

```bash
bash scripts/gate.sh               # all tests and all checks
python3 scripts/build_indexes.py   # rebuild the generated indexes
python3 scripts/check_context.py   # run the context checks
```

## Plan archive

The v1 plan is closed. See the [acceptance record](./docs/acceptance.md) for limits and unverified behavior. For new plans, use [ralph-looper](https://github.com/dullroar/ralph-looper). See [docs/ralph-looper.md](./docs/ralph-looper.md).

Some ideas here were taken from [Ponytail](https://github.com/DietrichGebert/ponytail) with great gratitude.

## License

MIT. See [LICENSE](./LICENSE).
