# Research record: agent harnesses

This record holds verified facts about the three coding agents. The adapter steps and the installer step of plan `dream-v1` read it. A fact is verified when it comes from the current official documentation (a URL is given) or from an installed version ("observed"). An observed fact about a storage format is not a documented interface. The vendor can change it without notice. `~` is the home directory.

verified-on: 2026-12-02

Checked on Linux (WSL2). Observed versions: Claude Code 2.1.333, Codex CLI 0.169.0, GitHub Copilot CLI 1.0.107.

## Summary for the implementers

| Topic | Claude Code | Codex | Copilot CLI |
| --- | --- | --- | --- |
| User skill directory | `~/.claude/skills/<name>/` | `~/.agents/skills/<name>/` | `~/.copilot/skills/<name>/` or `~/.agents/skills/<name>/` |
| Start a skill | `/dream` | `$dream` (or `/skills`) | `/dream` in the prompt |
| Memory for a repository | Local Markdown files, one directory for each repository | Local files, one global store for all repositories | On the GitHub servers. No read interface. |
| Session history | Local JSON Lines files | Local JSON Lines files | Local JSON Lines files and a SQLite database |
| Field that maps a session to a directory | `cwd` on each message record | `payload.cwd` in the first record | `cwd` and `git_root` in `workspace.yaml` |
| Documented read or export interface | None. The memory files are documented as plain files. | None. The documentation says you can inspect the files. | None for memory. Session sharing exists (link, gist or file). |

Decisions that follow from the facts:

1. Install the two skills in three directories: `~/.claude/skills/`, `~/.agents/skills/` and `~/.copilot/skills/`. Codex and Copilot both read `~/.agents/skills/`. If the installer writes to `~/.agents/skills/` and to `~/.copilot/skills/`, Copilot can show the skill two times. The documentation does not say what Copilot does with two skills of the same name. Recommendation: install to `~/.claude/skills/` and `~/.agents/skills/` only, and let step `71-harness-check` confirm that Copilot finds the skill there.
2. Use only the `name` and `description` front-matter keys in `SKILL.md`. All three agents accept them. Codex and Copilot require both. Other keys are specific to one agent.
3. All session and memory formats are observed, not documented. Each adapter must check the shape that it reads and must return `failed` for a shape that it does not know.
4. The Copilot memory is not readable. The Copilot adapter reads only the local session history and reports `server-side memory not accessible`.

## Claude Code

- Version checked: 2.1.333 (observed).
- User-level skill directory, and how the user starts a skill: `~/.claude/skills/<skill-name>/SKILL.md`. The user types `/skill-name`, with optional arguments. Claude can also load a skill by itself from the `description`. All front-matter keys are optional. `name` defaults to the directory name. Claude Code finds a new skill in the current session; `/reload-skills` forces it. Source: <https://code.claude.com/docs/en/skills>.
- Project memory store: `~/.claude/projects/<project>/memory/`. It holds `MEMORY.md` (an index with one line for each memory) and one Markdown topic file for each memory. A topic file has YAML front matter with a `type` key (`user`, `feedback`, `project` or `reference`). The documentation says that `<project>` "is derived from the git repository, so all worktrees and subdirectories within the same repo share one auto memory directory". Outside a Git repository, the project root is used. The store is on the local machine only. The settings `autoMemoryDirectory` and `CLAUDE_CODE_PROJECT_DIR_NAME` can move it. Source: <https://code.claude.com/docs/en/memory>.
- How `<project>` is spelled: observed, not documented. It is the absolute path with each `/` and each `.` changed to `-`. Example: the path `/work/my.repo` gives `-work-my-repo`. This change loses information: two different paths can give the same name. An adapter must not derive the repository from the directory name alone. It must confirm with the `cwd` field of a session record in the same directory when one exists, and it must report the match as not exact when none exists.
- Session transcript store: observed. `~/.claude/projects/<project>/<session-uuid>.jsonl`, one JSON object on each line. Here `<project>` is the directory where the session started, which can be a subdirectory or a parent of the repository. Records with `type` `user` or `assistant` have `cwd` (absolute path), `gitBranch`, `sessionId`, `timestamp`, `uuid`, `isSidechain` and `message` (`role` and `content`; `content` is a string or a list of blocks with `type` `text`, `tool_use` or `tool_result`). Many other record types exist (for example `attachment`, `file-history-snapshot`, `api-request`, `ai-title`). An adapter reads only `user` and `assistant` records and ignores the others. A directory `<session-uuid>/` can exist beside the file. Claude Code deletes old transcripts after the `cleanupPeriodDays` period (documented on the memory page).
- Instruction and rule files that it loads: `~/.claude/CLAUDE.md` and `~/.claude/rules/` (user level); `CLAUDE.md`, `.claude/CLAUDE.md` and `CLAUDE.local.md` in the working directory and each directory above it; `.claude/rules/*.md`; `CLAUDE.md` files in subdirectories on demand. From version 2.1.277 it reads `AGENTS.md` when no `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` exists in the working directory or above it. Source: <https://code.claude.com/docs/en/memory>.
- A documented export or read interface: none for memory or transcripts. The memory files are documented as plain Markdown that the user can edit or delete.
- A native memory-maintenance or "dream" command: not in the official memory page (checked 2026-12-02; the page has no text about "dream" or consolidation). Reports from third parties describe an "auto-dream" feature and a `/dream` command. These reports are not verified. The skills page says that a personal skill with the name of a built-in command replaces that command in a local terminal session.

## Codex

- Version checked: codex-cli 0.169.0 (observed).
- User-level skill directory, and how the user starts a skill: `$HOME/.agents/skills/<name>/SKILL.md`. Other locations: `.agents/skills` in the working directory and in each directory up to the repository root, `/etc/codex/skills`, and skills that come with Codex. `SKILL.md` must have `name` and `description`. The user types `$` and the skill name, or runs `/skills`. Codex can also choose a skill from the `description`. Two skills with the same name are not merged; both appear. Codex follows a symbolic link to a skill folder. Source: <https://learn.chatgpt.com/docs/build-skills> (the address `developers.openai.com/codex/skills` redirects to it).
- Older location: observed. A directory `~/.codex/skills/` exists on the checked machine and holds a skill. The current documentation page does not list it. Do not install there.
- Memory store: documented location, observed format. "Codex stores memories under your Codex home directory. By default, that's `~/.codex`." A new profile uses `~/.codex/memories_v2/`. An existing `~/.codex/memories/` stays in use. The feature is off by default (`[features] memories = true`). The documentation calls the files generated state and does not describe them. Source: <https://learn.chatgpt.com/docs/customization/memories>.
- Memory format (observed in `~/.codex/memories/`): `MEMORY.md`, `memory_summary.md`, `raw_memories.md` and a directory `rollout_summaries/`. The store is global. It is not one store for each repository. In `MEMORY.md`, each block starts with a heading `# Task Group: ...` and has a line `applies_to: cwd=<absolute path>; ...`. That line is the only link from a memory to a directory. A database `~/.codex/memories_1.sqlite` has a table `stage1_outputs` with `thread_id`, `raw_memory` and `rollout_summary`; `thread_id` is a session identifier.
- How a memory maps to a repository: by the `applies_to: cwd=` line (observed). A block with no such line, or with a path that is not the work tree or below it, is ambiguous and must be excluded.
- Session transcript store: observed. `~/.codex/sessions/YYYY/MM/DD/rollout-<timestamp>-<uuid>.jsonl`. Each line has `timestamp`, `type` and `payload`. The first line has `type` `session_meta`; its payload has `id`, `cwd`, `git`, `cli_version` and `timestamp`. Lines with `type` `response_item` hold the messages (`payload.role`, `payload.content`). Lines with `type` `turn_context` also have `payload.cwd`. Other types exist (`event_msg`, `world_state`). The file `~/.codex/history.jsonl` has one line for each user prompt (`session_id`, `ts`, `text`) and no directory.
- Instruction files that it loads: `AGENTS.md` in the repository, and `~/.codex/AGENTS.md` (observed to exist). The memories page says to keep required team rules in `AGENTS.md`. Configuration: `~/.codex/config.toml`, and `.codex/config.toml` in a project.
- A documented export or read interface: none. The memories page says you can inspect the files, and advises against hand edits as the main control.
- A native memory-maintenance or "dream" command: no command with that name is documented. Codex has its own background memory generation and a "global memory consolidation" step (`memories.consolidation_model`). `/memories` controls memory use for one chat.

## Copilot

- Version checked: GitHub Copilot CLI 1.0.107 (observed). No editor extension was checked.
- User-level skill directory, and how the user starts a skill: `~/.copilot/skills` or `~/.agents/skills`. Project skills: `.github/skills`, `.claude/skills` or `.agents/skills`. `SKILL.md` needs `name` and `description`; `license` and `allowed-tools` are optional. The user writes the skill name with a leading slash in the prompt, for example `/dream`. Copilot can also choose a skill from the `description`. `/skills list`, `/skills reload` and `/skills get NAME` manage skills. Source: <https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills>.
- Repository memory: on the GitHub servers. Copilot Memory holds repository-level facts (shared with collaborators) and user-level preferences. A repository owner sees and deletes facts in the repository settings. The default expiry is 90 days. The documentation states: "The SDK does not provide APIs to list, edit, or delete memories." No local memory file is documented for the CLI. In the CLI, `/memory on`, `/memory off` and `/memory show` control the feature. Source: <https://docs.github.com/en/copilot/concepts/agents/copilot-memory>.
- A supported interface to read the server part: none. Not accessible. A web search result (not opened) says that VS Code has an experimental option to keep repository memories in `.github/copilot-memories.jsonl` in the repository. If that file exists in a target repository, the `documents` adapter can read it as a normal file. This is not verified.
- Session history store: documented location, observed format. The CLI keeps "the complete record of each session under `~/.copilot/session-state/`" and a subset in a SQLite database `~/.copilot/session-store.db`. Sessions are also synced to the GitHub account by default. Source: <https://docs.github.com/en/copilot/concepts/agents/copilot-cli/chronicle>.
- Session format (observed): `~/.copilot/session-state/<session-id>/workspace.yaml` has the keys `id`, `cwd`, `git_root`, `branch` and `name`. `events.jsonl` in the same directory has one JSON object on each line with `type`, `timestamp`, `id`, `parentId` and `data`. The types `user.message` (`data.content`) and `assistant.message` (`data.content`, `data.toolRequests`) hold the conversation. `tool.execution_start` has `data.toolName`. Many other types exist. The database has the tables `sessions` (`id`, `cwd`, `repository`, `branch`, `summary`, `created_at`, `updated_at`), `turns` (`session_id`, `turn_index`, `user_message`, `assistant_response`, `timestamp`) and `checkpoints`. The documentation says not to edit the database.
- How a session maps to a repository: `git_root` in `workspace.yaml` (or `cwd` when `git_root` is absent). Use the files in `session-state/` as the source. Use the database only when it is opened read-only.
- Instruction files that it loads: `~/.copilot/copilot-instructions.md` and `~/.copilot/instructions/*.instructions.md` (user level); `.github/copilot-instructions.md`, `.github/instructions/`, `AGENTS.md`, `CLAUDE.md`, `.claude/CLAUDE.md` and `GEMINI.md` in the repository. Source: a search summary of <https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions>; the page itself was not opened.
- A documented export or read interface: none for memory. A session can be shared as a link, a secret gist or a file. Business and Enterprise administrators can export user-level preferences.
- A native memory-maintenance or "dream" command: none documented. `/chronicle` queries the session history.

## Name conflicts

- No user-level skill named `dream` or `dream-now` exists on the checked machine in `~/.claude/skills/`, `~/.codex/skills/`, `~/.agents/skills/` or `~/.copilot/skills/` (observed).
- Claude Code: a built-in `/dream` command is reported by third parties and is not in the official documentation. If it exists, the documented rule is that the personal skill replaces it in a local terminal session. Step `71-harness-check` must check which one runs.
- Codex and Copilot: no built-in command named `dream` is documented.
- Alternative names if a conflict is found: `repo-dream` and `repo-dream-now` (the installer option `--name-prefix repo-`).

## Windows and WSL

- The three agents keep their stores below the home directory of the operating system user. A Windows install uses the Windows profile directory. A WSL install uses the Linux home directory. These are separate stores. A session that ran in Windows is not in the WSL store.
- The paths on Windows were not checked. Expected, not verified: the same relative paths below `%USERPROFILE%` (`.claude`, `.codex`, `.agents`, `.copilot`). Step `71-harness-check` must record the real paths.
- Path matching: a session that ran in Windows has a `cwd` in Windows form. A session that ran in WSL has a POSIX `cwd`. An adapter compares real paths on the same operating system only. It does not translate between the two forms in this version.

## Synthetic examples

All content below is invented. The field names are the observed names. `/work/demo` stands for the absolute path of the target repository. Tests write the real temporary path there at run time.

Claude Code memory topic file, `~/.claude/projects/-work-demo/memory/feedback_tests.md`:

```markdown
---
name: feedback-tests
description: Run the unit tests before each commit
type: feedback
---

Run `make test` before each commit. The owner asked for this after a broken build.
```

Claude Code memory index, `~/.claude/projects/-work-demo/memory/MEMORY.md`:

```markdown
- [Tests before commit](feedback_tests.md) — run the unit tests before each commit
```

Claude Code transcript lines, `~/.claude/projects/-work-demo/11111111-1111-4111-8111-111111111111.jsonl`:

```json
{"type":"user","uuid":"a1","parentUuid":null,"sessionId":"11111111-1111-4111-8111-111111111111","cwd":"/work/demo","gitBranch":"main","isSidechain":false,"timestamp":"2026-01-05T10:00:00.000Z","message":{"role":"user","content":"Why does the build fail?"}}
{"type":"assistant","uuid":"a2","parentUuid":"a1","sessionId":"11111111-1111-4111-8111-111111111111","cwd":"/work/demo","gitBranch":"main","isSidechain":false,"timestamp":"2026-01-05T10:00:09.000Z","message":{"role":"assistant","content":[{"type":"text","text":"The build needs the file config/build.toml."},{"type":"tool_use","id":"t1","name":"Read","input":{"file_path":"config/build.toml"}}]}}
{"type":"file-history-snapshot","messageId":"a2","snapshot":{},"isSnapshotUpdate":false}
```

Codex session lines, `~/.codex/sessions/2026/01/05/rollout-2026-01-05T10-00-00-22222222-2222-4222-8222-222222222222.jsonl`:

```json
{"timestamp":"2026-01-05T10:00:00.000Z","type":"session_meta","payload":{"id":"22222222-2222-4222-8222-222222222222","cwd":"/work/demo","cli_version":"0.169.0","timestamp":"2026-01-05T10:00:00.000Z","git":{"branch":"main"}}}
{"timestamp":"2026-01-05T10:00:01.000Z","type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"Why does the build fail?"}]}}
{"timestamp":"2026-01-05T10:00:08.000Z","type":"response_item","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"The build needs the file config/build.toml."}]}}
```

The `type` values of the content parts (`input_text`, `output_text`) and the content of `git` are an assumption. They were not inspected. The adapter must accept a part that has a `text` key and must not depend on the `type` of the part.

Codex memory block in `~/.codex/memories/MEMORY.md`:

```markdown
# Task Group: Build of the demo repository

scope: Build and test of the demo repository.
applies_to: cwd=/work/demo; reuse_rule=check the build file again before use.

## Task 1: Repair the build, success

- The build needs config/build.toml. Run make test before a commit.
```

Copilot session, `~/.copilot/session-state/33333333-3333-4333-8333-333333333333/workspace.yaml`:

```yaml
id: 33333333-3333-4333-8333-333333333333
cwd: /work/demo
git_root: /work/demo
branch: main
name: Repair the build
```

Copilot session, `events.jsonl` in the same directory:

```json
{"type":"session.start","id":"e1","parentId":null,"timestamp":"2026-01-05T10:00:00.000Z","data":{"sessionId":"33333333-3333-4333-8333-333333333333","copilotVersion":"1.0.107"}}
{"type":"user.message","id":"e2","parentId":"e1","timestamp":"2026-01-05T10:00:01.000Z","data":{"content":"Why does the build fail?"}}
{"type":"assistant.message","id":"e3","parentId":"e2","timestamp":"2026-01-05T10:00:08.000Z","data":{"content":"The build needs the file config/build.toml.","toolRequests":[]}}
{"type":"tool.execution_start","id":"e4","parentId":"e3","timestamp":"2026-01-05T10:00:09.000Z","data":{"toolName":"view","toolCallId":"c1"}}
```
