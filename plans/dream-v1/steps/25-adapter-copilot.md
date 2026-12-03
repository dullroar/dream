---
id: 25-adapter-copilot
status: done
depends_on: [01-research-harnesses, 11-repo-identity, 15-records, 16-path-safety, 17-redaction]
touches:
  - src/dream/adapters/copilot.py
  - tests/test_dream_adapter_copilot.py
  - tests/fixtures/copilot/**
  - plans/dream-v1/steps/25-adapter-copilot.md
lane: none
gate: bash scripts/gate.sh test_dream_adapter_copilot.CopilotAdapterTests.test_exact_repository_match test_dream_adapter_copilot.CopilotAdapterTests.test_similar_name_excluded test_dream_adapter_copilot.CopilotAdapterTests.test_ambiguous_session_excluded test_dream_adapter_copilot.CopilotAdapterTests.test_malformed_record_gives_partial test_dream_adapter_copilot.CopilotAdapterTests.test_missing_store_is_unavailable test_dream_adapter_copilot.CopilotAdapterTests.test_unknown_format_is_failed_not_guessed test_dream_adapter_copilot.CopilotAdapterTests.test_watermark_skips_processed_sessions test_dream_adapter_copilot.CopilotAdapterTests.test_server_memory_reported_not_accessible
claimed_by: ""
claimed_at: ""
evidence: "the gate command of this step passed on 2026-12-02: 256 tests OK (2 skipped), the 8 named tests OK, gate ok"
---

# Read the GitHub Copilot memories and sessions of one repository

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- Read the section for GitHub Copilot in `docs/research/harnesses.md` first. Use only the stores and formats that the record gives. If the record says `unknown` for a store, do not read that store: report it as `unavailable` with the reason.
- `src/dream/adapters/copilot.py`: read the project memories (trust `agent_memory`) and the session history (trust `transcript`) that belong to the target repository. Read below `context.home` only.
- Match a session to the repository by the exact real path of the work tree or of a worktree of the same clone. Never match by the repository name or the remote name. Exclude a session that has no path, or that matches more than one repository, and count it in `excluded`.
- From a session, keep the user messages, the assistant text and the tool names. Do not keep tool output larger than a small limit. Apply `redact.redact` to each content.
- Put all knowledge of the storage format in this module. Record the format version that the adapter saw in `Coverage.format_version`. If the format is not one that the module knows, return `failed` with a reason. Do not guess.
- A bad record in a file gives `partial`, and the good records are still returned. A missing store gives `unavailable`. A source that the configuration turns off gives `disabled`.
- The watermark is a map from session identifier to (size, modification time, content hash). A session that did not change is not returned as new.
- The adapter is read-only. It opens files for reading only. For a SQLite store, open with the URI option `mode=ro`.
- Build the fixtures in `tests/fixtures/copilot/` from the synthetic examples in the research record. Invent all content. Do not copy a real session. Tests copy the fixture into a temporary home and write the temporary repository path into it at run time.
- The module has the attribute `ADAPTER` (an instance). `dream.adapters.load_adapters()` finds it by the module name.
- The server-side Copilot memory is not readable through a supported interface unless the research record says that it is. Report it in the coverage reason as `server-side memory not accessible`, and set the status to `partial` at best. Never report `complete` for a store that the adapter did not read.

## Required tests

Write these tests in `tests/test_dream_adapter_copilot.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_adapter_copilot.CopilotAdapterTests.test_exact_repository_match`
- `test_dream_adapter_copilot.CopilotAdapterTests.test_similar_name_excluded`
- `test_dream_adapter_copilot.CopilotAdapterTests.test_ambiguous_session_excluded`
- `test_dream_adapter_copilot.CopilotAdapterTests.test_malformed_record_gives_partial`
- `test_dream_adapter_copilot.CopilotAdapterTests.test_missing_store_is_unavailable`
- `test_dream_adapter_copilot.CopilotAdapterTests.test_unknown_format_is_failed_not_guessed`
- `test_dream_adapter_copilot.CopilotAdapterTests.test_watermark_skips_processed_sessions`
- `test_dream_adapter_copilot.CopilotAdapterTests.test_server_memory_reported_not_accessible`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `01-research-harnesses`: verify how the three coding agents store skills, memories and sessions.
- `11-repo-identity`: find the Git repository and give it a stable local identity.
- `15-records`: define the normalized record, the coverage report and the adapter interface.
- `16-path-safety`: check paths before any read or write.
- `17-redaction`: remove secrets and restricted files before any data leaves the machine.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes on the result

- The adapter returns no `agent_memory` record. The research record says that the Copilot memory is on the GitHub servers and has no read interface. Thus the best status is `partial`, with the reason `server-side memory not accessible`.
- The adapter reads `session-state/` only. It does not open `session-store.db`, because the research record says that the database holds a subset of `session-state/`.
- The adapter keeps the tool names from `tool.execution_start`. It keeps no tool output and no item of `data.toolRequests`, because the research record gives no shape for them.
- When the configuration turns the session history off, the status is `disabled`, because the session history is the only store that the adapter can read.
