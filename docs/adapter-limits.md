# Adapter limits

An adapter reads one source for one repository. This document tells you what each agent adapter reads, what it cannot read and the format versions that it knows.

An adapter does not make a source complete. Each agent stores its data in a format that is observed, not documented. The vendor can change it without notice. Each run reports the coverage of each source in `report.md`.

## Rules for all agent adapters

- The adapter reads below the home directory of the user on the operating system where the tool runs. It does not read the stores of Windows from WSL, or the stores of WSL from Windows. See [install.md](./install.md).
- A session or a memory belongs to the repository only by its real path. The path must be the work tree, a worktree of the same clone, or a directory below one of them that is not in a nested repository. The adapter never uses the repository name, a branch name or a remote name.
- The adapter excludes a session that has no absolute path, a session of a different repository, and a session that names more than one repository.
- The adapter does not translate between a Windows path and a POSIX path.
- The adapter checks the shape of each record that it uses. For a shape that it does not know, it reports `failed` and returns no records. It does not guess.
- The adapter removes secret-like values from each text.
- The adapter only reads. It opens each file for reading. It never writes to a native agent memory store.
- Session transcripts are read only when `repository.include_session_history` is `true`. They are sent only when the authorization has `--allow-transcripts`.

## Claude Code

Format version known: Claude Code 2.1.333 (observed).

Reads:

- Project memory: `~/.claude/projects/<project>/memory/*.md`. One file gives one record.
- Session history: `~/.claude/projects/<project>/<session>.jsonl`. Only the lines with the type `user` or `assistant`. It keeps the user text, the assistant text and the tool names.

Cannot read, or does not read:

- Tool input and tool output in a session. The research record does not give the fields of a tool result.
- All other line types of a session file (for example attachments and file history).
- The directory `<session>/` beside a session file.
- A memory directory that the settings `autoMemoryDirectory` or `CLAUDE_CODE_PROJECT_DIR_NAME` moved.
- Transcripts that Claude Code already deleted after its `cleanupPeriodDays` period.

Limits of the match: the name of the project directory loses information, so two paths can give the same name. The sessions in the same directory confirm the match. If the directory has no session with a path, the adapter accepts an equal name and reports that the match is not exact. If the directory has sessions of this clone and of another location, the memory is ambiguous and is excluded.

## Codex

Format version known: Codex CLI 0.169.0 (observed).

Reads:

- Session history: `~/.codex/sessions/**/rollout-*.jsonl`. The `session_meta` line gives the session and its path. The `response_item` lines give the user text and the assistant text.
- Memories: `~/.codex/memories/MEMORY.md`. The store is global, not one store for each repository. A block belongs to the repository only by its line `applies_to: cwd=<path>`.

Cannot read, or does not read:

- Tool names and tool output. The research record gives no shape for a tool call.
- `~/.codex/memories_v2/`, the store of a new profile. A new Codex profile keeps its memories there, so the adapter can find no memory for such a profile.
- `memory_summary.md`, `raw_memories.md`, `rollout_summaries/`, `memories_1.sqlite` and `history.jsonl`. They have no documented format or no link to a directory.
- Memories when the Codex memory feature is off. It is off by default.

## GitHub Copilot

Format version known: GitHub Copilot CLI 1.0.107 (observed). No editor extension was checked.

Reads:

- Session history: `~/.copilot/session-state/<session-id>/workspace.yaml` (the path of the session) and `events.jsonl` in the same directory. It keeps the user text, the assistant text and the tool names.

Cannot read:

- **The Copilot memory.** It is on the GitHub servers. No supported interface reads it. The adapter returns no memory record. Each coverage report has the reason `server-side memory not accessible`. Thus the status of the Copilot source is never `complete`.
- `session-store.db`. It holds a subset of the session state. The adapter opens no database.
- Tool output and the items of `toolRequests`. The research record gives no shape for them.
- Sessions of the editor extensions.
- Sessions that exist only in the GitHub account.

## Repository sources

These adapters read files of the repository and its Git history. They do not depend on an agent format.

- `repository_memory`: the memory folder (`repository.memory_directory`) at all depths.
- `git`: commit subjects, dates, IDs and changed paths. This adapter does not read source code or GitHub About text.
- `instructions` and `skills`: the instruction files, the skills and the documents of the repository.
- Document selection includes README files and Markdown under docs, specs, plans and adr. The extra root guides HANDOFF.md, DISCOVERY.md and ROADMAP.md require explicit [selection](configuration.md#apply). Selecting documents for edits does not restrict the other sources to that list.
- Earlier dreams: the decisions of earlier runs for the same clone, from the state directory.

## Cross-session comparison

The CLI groups observations by shared evidence or memory path. It also compares two to eight observations with the same first specific name in backticks. This can connect a correction in one session to an older note from another. The match is a way to find evidence. It cannot prove that two events are independent or that a claim is true. Different names, large groups, excluded sources and incremental runs can leave related claims apart.

The skills use the coding agent to check current files and public wording separately. Local-only reviews skip remote checks. The CLI does not upload implementation files to perform this comparison.
