# Configuration

This document describes each configuration key, the authorization command and the repository file.

## Files and directories

| File | Location | Who writes it |
| --- | --- | --- |
| User configuration `config.toml` | The configuration directory | You |
| Authorizations `policy.toml` | The configuration directory | Only `dream authorize` |
| Price table `pricing.toml` (optional) | The configuration directory | You. It replaces the full built-in table. |
| Repository file `.dream.toml` (optional) | The root of the target repository | The repository. It is not trusted. |
| State database and run artifacts | The state directory | The tool |

The configuration directory:

- Linux and macOS: `$XDG_CONFIG_HOME/dream/`. The default is `~/.config/dream/`.
- Windows: `%LOCALAPPDATA%\dream\.config\`.
- The variable `DREAM_CONFIG_DIR` replaces it.

The state directory:

- Linux and macOS: `$XDG_STATE_HOME/dream/`. The default is `~/.local/state/dream/`.
- Windows: `%LOCALAPPDATA%\dream\state\`.
- The variable `DREAM_STATE_DIR` replaces it.

The API key is not in a file. Set the environment variable `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`.

Start from [sample-config.toml](./sample-config.toml). A key that is absent has its default. An unknown section or an unknown key is an error. A value of the wrong type is an error.

## Keys

### `[models]`

| Key | Default | Meaning |
| --- | --- | --- |
| `provider` | empty | `anthropic` or `openai`. A run needs it. |
| `extraction` | empty | The exact model identifier for the extract phase. Use an economy model. A run needs it. |
| `consolidation` | empty | The exact model identifier for the consolidate and critique phases. Use a stronger model. A run needs it. |

### `[sources]`

Each key is `true` or `false`. The default of each key is `true`. A source that is `false` is not read.

| Key | Source |
| --- | --- |
| `claude_code` | Claude Code memories and sessions of the repository. |
| `codex` | Codex memories and sessions of the repository. |
| `copilot` | GitHub Copilot CLI sessions of the repository. |
| `repository_memory` | The memory folder of the repository. |
| `git` | The Git history since the last dream. |
| `instructions` | The instruction files of the repository (for example `AGENTS.md`). |
| `skills` | The skills of the repository. |

See [adapter-limits.md](./adapter-limits.md) for what each agent source can and cannot read.

### `[repository]`

| Key | Default | Meaning |
| --- | --- | --- |
| `memory_directory` | `memory` | The memory folder, relative to the repository root. It must be inside the repository. |
| `incremental` | `true` | Read only the changes since the last dream. `--full-audit` reads all sources again for one call. |
| `include_session_history` | `true` | Read the session transcripts. The tool sends them only when the authorization permits transcripts. |

### Apply

The default is `allowed_paths = []`. This permits Markdown memory only. To allow selected documents as well, put exact paths in the user file. This example applies to each repository that uses this configuration.

```toml
[apply]
allowed_paths = ["README.md", "AGENTS.md", "docs/guide.md"]
```

For one clone, use `dream doctor` in the clone. The repository check for documents shows the effective list and the path to `apply/<clone_id>.toml` in your private configuration directory. Put only this key in that file, without a section header.

```toml
allowed_paths = ["README.md", "AGENTS.md", "docs/tool-reference.md"]
```

This list replaces the global list. An empty list restores memory-only access for that clone. Remove the override to inherit the global list. Linked worktrees share a key based on the common Git directory. Check again if you move or clone the repository. The file does not authorize a provider, transcripts or automatic edits.

Use root `README.md`, `AGENTS.md`, `HANDOFF.md`, `DISCOVERY.md`, `ROADMAP.md` or individual current Markdown guides under `docs/`. The last three root guides become document sources only when selected. Check what a provider run can send before you authorize it. Do not list runtime inputs, specifications, generated files or executable examples. The parser rejects globs and paths outside these locations. A repository cannot grant permission through `.dream.toml`. Each correction needs review and approval.

This setting does not limit the documents the adapters read. On a Git change, the tool also revisits these selected documents even if their text did not change. This can increase the cost. Check `dream --dry-run` before the next submission.

### `[safety]`

| Key | Default | Meaning |
| --- | --- | --- |
| `filter_secrets` | `true` | Remove secret-like values before any text leaves the machine. |
| `require_review` | `true` | A human must approve each action. |
| `auto_commit` | `false` | The tool never commits. Keep it `false`. |
| `auto_push` | `false` | The tool never pushes. Keep it `false`. |
| `cross_repository_context` | `false` | This version never sends data of another repository. |

### `[budget]`

| Key | Default | Meaning |
| --- | --- | --- |
| `max_cost_usd` | `2.0` | The cost ceiling of one dream in US dollars. `--max-cost-usd` sets it for one call. |
| `skip_unchanged` | `true` | When nothing changed since the last dream, send nothing. |
| `allow_synchronous_fallback` | `false` | Must be `false`. The value `true` is an error. The tool never changes from batch requests to standard requests. |

### `[limits]`

Each value is an integer of 1 or more. `max_retries` can be 0.

| Key | Default | Meaning |
| --- | --- | --- |
| `max_input_tokens` | `100000` | The maximum input tokens of one request. |
| `max_output_tokens` | `8000` | The maximum output tokens of one request. |
| `max_batch_requests` | `1000` | The maximum number of requests in one batch. |
| `max_retries` | `2` | The number of retries of a request that failed. |

### `[retention]`

| Key | Default | Meaning |
| --- | --- | --- |
| `artifact_days` | `30` | `dream purge` deletes the local artifacts of finished runs that are older than this number of days. It can be 0. |

### `[escalation]`

| Key | Default | Meaning |
| --- | --- | --- |
| `on_conflict` | `true` | In the consolidate phase, send a group of candidates to the stronger model when its sources conflict. |
| `on_missing_evidence` | `true` | Send a group to the stronger model when a candidate has no evidence that the tool can find. |
| `max_candidates_per_request` | `20` | A group with more candidates than this number goes to the stronger model. |
| `high_risk_actions` | `["forget", "reconcile"]` | A group with one of these operations goes to the stronger model. |

The extract phase always uses the economy model. The other consolidate groups also use it. The tool makes this decision. No model output chooses a model.

### Critique phase

The owner decision for the first pilot is to keep the critique phase off. This version has no configuration key for the critique phase. A key `critique` is an unknown key and gives an error.

## Authorization

The default is to deny. No data leaves the machine until you authorize the repository and the provider:

```bash
dream authorize --provider anthropic --classification personal
dream authorize --provider anthropic --classification personal --allow-transcripts
dream authorize --revoke
```

- `--provider NAME`: a provider to permit. Repeat it for more providers. If you omit it, the command uses `models.provider`.
- `--classification personal|work|public`: required. Do not use `work` in this version. See [billing-and-retention.md](./billing-and-retention.md).
- `--allow-transcripts`: permit the session transcripts of the agents as a source. Without it, the tool does not send transcripts.
- `--revoke`: remove the authorization of the repository. Do not use it with other options.
- `--dry-run`: show what the tool will send and to which provider, and write nothing.

Before it writes, the command shows the repository, the provider, the classification, the sources and whether transcripts are permitted. The authorization is in `policy.toml`. Its key is the identity of the local clone. A second clone of the same remote has no authorization. Run the command again in that clone.

## The repository file can only narrow

A repository can contain `.dream.toml` at its root. It has the same sections as `config.toml`. The repository file is not trusted, so it can only narrow a value:

- It can set a source to `false`. It cannot set a source to `true`.
- It can make a cost ceiling, a limit, `artifact_days` or `max_candidates_per_request` smaller. It cannot make them larger.
- It can set `filter_secrets`, `require_review`, `incremental`, `skip_unchanged`, `on_conflict` and `on_missing_evidence` to `true`. It cannot set them to `false`.
- It can set `include_session_history`, `auto_commit`, `auto_push` and `cross_repository_context` to `false` only.
- It can add entries to `high_risk_actions`. It cannot remove one.
- It can never set the provider, a model, `memory_directory`, an authorization or `allow_synchronous_fallback`.

For each value that the tool refuses, it prints a warning, and your value stays. If `.dream.toml` is a symbolic link, the tool does not read it.
