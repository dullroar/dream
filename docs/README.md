# Documents

This folder holds documents for humans: design notes, references and guides.
Edit this index by hand. Add one line each time you add a file.

| File | What it is for |
| --- | --- |
| [install.md](./install.md) | Install and uninstall the tool and its skills. Skill names in each agent. Windows and WSL. |
| [configuration.md](./configuration.md) | Each configuration key, the authorization command, and the repository file that can only narrow. |
| [sample-config.toml](./sample-config.toml) | A complete sample configuration with the decisions of the owner. |
| [billing-and-retention.md](./billing-and-retention.md) | API billing, batch prices, the cost ceiling, and what the tool sends, stores and deletes. |
| [review-and-rollback.md](./review-and-rollback.md) | Review, approve, reject, apply, stale runs and rollback. |
| [adapter-limits.md](./adapter-limits.md) | What each agent adapter reads, what it cannot read, and the format versions that it knows. |
| [demo.md](./demo.md) | The synthetic demonstration: run the full pipeline with a fake provider and no network call. |
| [scheduler.md](./scheduler.md) | Example `cron` line and Windows scheduled task for `dream collect --all`. |
| [controls-adoption.md](./controls-adoption.md) | How the pinned controls were adopted, the receipt and the rollback. |
| [prit.md](./prit.md) | The `/prit` skill: commit check, push, PR, merge and cleanup in five scripts. |
| [ralph-looper.md](./ralph-looper.md) | How agents run a plan with the `ralph-looper` tool. |
| [plan-preflight.md](./plan-preflight.md) | How to run the plan preflight checker on one plan or on all plans. |
| [routing.md](./routing.md) | Which executor does which kind of work. |
| [requirements.md](./requirements.md) | The source requirements for the tool. The plan `dream-v1` implements them. |
| [research/harnesses.md](./research/harnesses.md) | Verified facts about Claude Code, Codex and Copilot: skill paths, memory stores, session stores. An operator fills it. |
| [research/providers.md](./research/providers.md) | Verified facts about the OpenAI and Anthropic APIs: batch, limits, retention, prices. An operator fills it. |
| [kickoff.md](./kickoff.md) | Audit a repository before a new project and leave verified fixes in an unmerged PR. |
| [kickoff-pilot.md](./kickoff-pilot.md) | The two-repository kickoff test and comparison with the memory workflow. |
| [acceptance.md](./acceptance.md) | Acceptance evidence, limits and work that remains. |
| [records/live-smoke.md](./records/live-smoke.md) | Standard API smoke tests for both providers. |
| [records/harness-check.md](./records/harness-check.md) | Installed skill and shell checks in WSL. |
| [records/pilot.md](./records/pilot.md) | The first repository pilot and the owner decision. |
