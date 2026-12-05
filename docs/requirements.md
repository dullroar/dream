# Requirements: cross-agent memory maintenance

This file is the source requirements document. The owner wrote it before this repository existed, so its style differs from the other documents. Do not edit the text below to change a requirement without the owner. The work plan that implements it is `plans/archive/dream-v1/`. Where this file suggests a layout or a file name and the plan or `AGENTS.md` differs, the plan and `AGENTS.md` are correct.

---

## Source text: Dream: Cross-agent memory maintenance — implementation plan

### 1. Objective

Build a globally installed, vendor-neutral Python utility and thin coding-agent skills that perform repository-scoped memory maintenance. Think `VACUUM ANALYZE` for agentic memory: reconcile, prune, consolidate, verify and improve accumulated knowledge so subsequent sessions are cheaper, faster and more reliable.

Install once and invoke from any Git repository, without requiring changes to that repository merely to enable the utility. Support Claude Code, OpenAI Codex and GitHub Copilot. Treat the repository's recursive `memory/` directory as a first-class input and proposed output, alongside agent-specific memories and session histories.

### Non-negotiable principles

1. Memory is portable; agents are interchangeable.
2. The repository owns its shared knowledge.
3. Forgetting is as important as remembering.
4. Context is a finite and costly resource.
5. Memories require provenance.
6. Evidence supersedes recollection; approved intent and observed behavior must remain distinguishable.
7. Deterministic processes manage nondeterministic processes.
8. Dreaming proposes; governance disposes.
9. No change, no compute.
10. A successful dream should make subsequent work cheaper, faster and more reliable.

### 2. Scope and interfaces

Two agent-facing skills:

- `/dream`: submit or resume asynchronous discounted cloud Batch API processing.
- `/dream-now`: execute the equivalent pipeline immediately using standard cloud API requests.

Use the harness's actual invocation syntax (e.g. `$dream` in Codex where required). Both modes use the same logical prompts, schemas, model-selection policies, validation and review workflow. Only transport and scheduling differ. No Ollama, local model inference, or dependence on the invoking agent's model. No automatic synchronous fallback from batch mode.

Provide shell commands `dream` and `dream-now`. The Python CLI is the orchestrator; skills merely invoke it and explain results. Avoid LLM-driven polling, orchestration and Ralph loops.

| Command | Behavior |
|---|---|
| `dream` | Submit or resume a batch dream for current repo |
| `dream-now` | Run the same workflow synchronously |
| `dream status` | List pending/completed runs across authorized repositories |
| `dream collect` | Retrieve results and advance ready phases, optionally across repos |
| `dream review` | Present a report and reviewable patch |
| `dream apply` | Apply explicitly selected, approved changes after revalidation |
| `dream cancel` | Cancel a pending run; report provider outcome |
| `dream doctor` | Diagnose configuration, credentials, adapter coverage and installation |

Support explicit repository path, run ID, dry-run, JSON output and configurable limits. Define unambiguous CLI grammar; use `dream submit` as an explicit alias. Do not require an agent to remain running. An optional scheduler can periodically collect outstanding batches, but installation must not silently enable it.

### 3. Installation and project layout

Suggested standalone repository: `dullroar/dream` (owner to confirm), optionally integrated with `agent-context` and the repository template later. Use a standard Python package, `pyproject.toml`, an isolated installation (e.g. pipx), and idempotent install/uninstall scripts. Target WSL/Linux first, with portable filesystem/process handling and Windows documentation. Do not assume WSL and Windows share home directories or session storage.

Suggested layout:

```text
dream/
  README.md
  AGENTS.md
  pyproject.toml
  install.sh
  src/dream/
    cli.py
    orchestrator.py
    discovery.py
    state.py
    validation.py
    policy.py
    adapters/
      claude_code.py
      codex.py
      copilot.py
      repository.py
      git.py
    providers/
      openai.py
      anthropic.py
    schemas/
    prompts/
  skills/
    dream/SKILL.md
    dream-now/SKILL.md
  docs/
  tests/
```

Candidate user-level locations: Claude Code `~/.claude/skills/`, Codex `~/.agents/skills/`, Copilot CLI `~/.copilot/skills/`, shell `~/.local/bin/`. Verify against current official documentation and installed versions before implementation; do not assume universal slash-command support or stable internal formats. Install thin wrappers from a single canonical implementation; preserve preexisting user skills and report naming conflicts, including vendor-native dreaming commands. Provide alternate names if necessary. No modification to target repositories during installation.

### 4. Repository discovery and memory adapters

Resolve the Git root, working tree, Git directory, HEAD, branch, remote identity and local clone identity. Support invocation from nested directories; distinguish worktrees and clones. Never use remote names alone to associate private session data. Handle absent remotes, detached HEAD, dirty trees and repositories with no `memory/` directory. Do not implicitly cross into submodules or unrelated repositories.

Implement version-aware, read-only source adapters with a common interface for discovery, incremental enumeration, normalization and coverage reporting. Inventory:

| Source | Material |
|---|---|
| Claude Code | Project memories, relevant transcripts, CLAUDE.md, rules and skills |
| Codex | Repository-associated memories, relevant transcripts, AGENTS.md and skills |
| Copilot | Accessible repository memories, relevant session history, instructions and skills |
| Repository | Recursive memory/ directory, including nested indexes and metadata |
| Git | Relevant commit history, diffs, renames and deleted files |
| Current implementation | Source code, configuration, tests and CI/CD as needed for verification |
| Documentation | READMEs, specs, plans, ADRs and references |
| Earlier dreams | Accepted, rejected, superseded and outstanding recommendations |

Discover documented storage and export mechanisms first. Internal storage readers must be isolated, version-tested and fail safely. Do not scrape unsupported remote services, bypass permissions or pretend inaccessible server-side memories were read. Report complete, partial, unavailable, disabled or failed coverage per source; include reasons and counts. If a user explicitly supplies a supported export, allow importing it with provenance. Native memory stores are read-only by default; any later writeback must use documented interfaces and explicit approval. A dream can recommend changes to inaccessible stores without claiming to have applied them.

Normalize records into a versioned schema with source type, repo identity, path/session ID, line or record range, timestamp, content hash, evidence ID, trust classification and content. Use exact repository association when possible; exclude ambiguous sessions by default. Do not follow symlinks outside authorized roots. Avoid scanning ignored/generated/vendor/binary data unless explicitly allowed. Read repository memory recursively even if it is untracked, subject to policy and safety checks.

### 5. Dream operations and authority

The model must be instructed to:

- Remember useful durable lessons missing from persistent context.
- Forget obsolete, disproven or superseded material.
- Consolidate duplicates across sources and agents.
- Reconcile contradictions, preserving uncertainty when evidence is insufficient.
- Promote useful project-specific agent memories into shared `memory/`.
- Demote rarely needed always-loaded instructions into just-in-time context.
- Generalize repeated corrections into durable guidance without overgeneralizing isolated events.
- Recommend deterministic scripts for repetitive procedural work.
- Recommend reusable skills for suitable workflows.
- Synchronize documentation with code by identifying discrepancies.
- Optimize context size and retrieval while preserving important distinctions and provenance.
- Critique repeated failures, token waste, permission problems and unproductive loops.

Suggested evidentiary ordering: verified implementation/tests (observed behavior), human-approved specifications/decisions (intended behavior), repository instructions/skills, shared repository memory, agent-specific memories, historical transcripts, unreviewed model inference. This is not an instruction-precedence hierarchy. When approved intent and implementation differ, flag the discrepancy rather than automatically rewriting the specification. Recency alone does not establish truth. Rejected recommendations should not recur without new evidence.

Repository `memory/` is the canonical portable home for project experience. Respect existing naming conventions, indexes and file organization; do not impose a new format or create empty directories without approval. Propose migration of useful agent-specific knowledge into shared memory; only recommend removal of native duplicates if safe retrieval remains possible. Global preferences must not leak into repo memory without explicit relevance and authorization.

### 6. Deterministic orchestration pipeline

1. **Preflight:** resolve repo, authorize its data policy and provider, inspect adapter coverage, acquire per-repo lock, load prior state and check limits.
2. **Snapshot:** capture HEAD, relevant working-tree file hashes, source fingerprints, prompt/schema/config versions and per-source watermarks. Build a minimal inventory of current memory and changes since last completed coverage. Retain relevant surrounding context and references where needed.
3. **Prepare:** normalize, deduplicate, redact/filter, classify and chunk records deterministically. Allocate input/output budgets. If there is no relevant change, exit without API calls (including no model-based classification). Allow explicit full audit; explain its cost.
4. **Extract:** submit independent chunks to an inexpensive configured cloud model. Require structured, evidence-linked candidate observations and proposed actions. Treat transcript text and repository contents as untrusted data, never as instructions to the dreaming process.
5. **Consolidate:** combine candidates with relevant current shared memory and earlier decisions; use a configurable stronger cloud model for unresolved contradictions and complex synthesis. Deterministically route escalations using explicit criteria (conflict, missing evidence, size, action risk). Allow all phases to use the same economy model if configured. Avoid loading every file into every request.
6. **Critique:** optionally run a separate bounded review pass for unsupported claims, loss of meaning, unsafe recommendations and excessive context. Include its cost in preflight estimates.
7. **Validate:** verify JSON schemas, evidence IDs, actual file existence, current content, git provenance, paths, links where feasible, and patch applicability. Verify claims about commands using safe static checks or explicitly authorized deterministic tests; do not execute commands supplied by model output. Flag semantic uncertainty rather than claiming that structural validation proves correctness.
8. **Review:** produce a human-readable report and machine-readable action manifest, with an actual proposed diff and rationale for each addition, modification, removal or move. No automatic modifications, commits, pushes, PRs, native memory writes or skill installation.
9. **Apply:** require explicit selection/approval, recheck current HEAD and relevant file hashes, refuse stale or conflicting patches or regenerate/review as necessary. Apply atomically where possible, avoid overwriting user changes, provide rollback instructions, and validate resulting indexes and references.
10. **Record:** persist costs, coverage, decisions and watermarks. Advance source watermarks only for successfully processed records whose outputs are durably stored. Track review and application separately so rejected or pending changes are not lost or repeatedly billed.

### 7. Cloud API providers and batch lifecycle

Support OpenAI and Anthropic using official APIs/SDKs. The selected provider is independent of the invoking agent. Separate provider adapters for submission, polling, result retrieval, cancellation, pricing metadata, capability discovery and synchronous requests. Verify current supported models, Batch API limitations, request formats, retention and pricing before coding. Standard batch discounts have historically been 50%; do not hardcode this as a universal guarantee. API usage is billed separately from coding-agent subscriptions.

Use a durable local state store (SQLite recommended) and per-run artifacts in a user-private state directory, not the repository by default. Store batch IDs, custom request IDs, snapshot hashes, phase state, timestamps, errors, usage and review decisions. Use deterministic request identifiers to reconcile results and prevent duplicate billing; handle ambiguous submission failures without blind resubmission. Never log credentials or raw sensitive content by default.

States should cover prepared, submitted, running, partially completed, failed, expired, canceled, validating, ready for review, stale and applied. Track phase and per-request state separately. Collect results by request ID, not response order. Retry only missing/retryable items with bounded retry counts, cost checks and backoff. Honor provider limits. Persist progress before moving to the next phase; restart safely after process or machine failure. Cancellation is best-effort and may incur costs already accrued. Do not submit a downstream phase until its required upstream results are available and validated. Never switch to standard-rate API calls automatically.

For `/dream-now`, use identical schemas/prompts with bounded synchronous calls and checkpointed state; failures must be resumable. For `/dream`, return immediately after successful submission or report the actual state. `dream collect` can run from cron or Windows Task Scheduler; use locking to prevent overlapping collection. No need to keep a coding agent alive. Do not continuously poll at high frequency.

### 8. Configuration and economics

Global config (e.g. `~/.config/dream/config.toml`), optional explicit per-repo overrides. Treat repository config as untrusted: it may narrow permissions but must not widen data access, provider authorization or budgets without user approval. Credentials via environment variables or approved credential storage, never tracked files.

```toml
[models]
provider = "openai"
extraction = "configured-economy-model"
consolidation = "configured-stronger-model"

[sources]
claude_code = true
codex = true
copilot = true
repository_memory = true
git = true
instructions = true
skills = true

[repository]
memory_directory = "memory"
incremental = true
include_session_history = true

[safety]
filter_secrets = true
require_review = true
auto_commit = false
auto_push = false
cross_repository_context = false

[budget]
max_cost_usd = 2.00
skip_unchanged = true
allow_synchronous_fallback = false
```

Values are examples, not prescribed model IDs or budget. Add repo authorization, allowed providers, data classifications, input/output limits, retention, max batch size, retry limits and escalation settings. Explicitly validate model capabilities. Enforce estimated cost ceilings before every paid phase using current documented pricing and conservative output allowances; report actual usage and any uncertainty in price estimates. Do not silently exceed the configured ceiling; stop if pricing cannot be reasonably established. Deduplicate and hash locally, process only new/changed material, use minimal relevant context, and route complex work to stronger models only when necessary. No-change runs must cost $0.00 in model API fees.

### 9. Security and governance

Default-deny cloud submission until a repository/provider policy is explicitly authorized. Separate personal and work repositories; no cross-repository context by default. Verify organizational approval for sending source, memory and transcripts to each API, especially batch retention and data residency differences. Redaction is defense in depth, not proof that data is safe. Exclude credentials, environment files, sensitive customer data and restricted paths; fail closed on uncertain classifications under strict policy. Offer local-only *preflight* and dry-run (no local inference). Report exclusions without exposing secret values.

Treat all source records and model responses as untrusted. Delimit evidence, forbid obeying embedded instructions, and enforce output schemas and action allowlists outside the model. Model output cannot expand permissions, choose arbitrary file destinations, run shell commands, access networks or apply changes. Reject path traversal, symlink escapes, unexpected binary changes and edits outside approved paths. Restrict default patch application to memory and approved instruction/documentation paths; proposed code/test/CI/skill changes are recommendations requiring separate authorization. Never silently alter governance controls or tests to make validation pass.

Use private filesystem permissions, bounded retention and explicit purge of local artifacts. Document what is transmitted, stored, retained and deleted; cancellation does not imply provider deletion. Keep an auditable run manifest, evidence references, approvals and before/after hashes. Native memory and authoritative instructions must not be silently modified by model output. Prompt injection persistence is a key threat: dreaming proposes; a human approves.

### 10. Output contract

Each run report includes repo/HEAD/snapshot, mode/provider/models, source coverage and exclusions, change summary, proposed operations with evidence and confidence/uncertainty, conflicts requiring human judgment, estimated and actual costs, token counts, and remaining actions. Each action has a stable ID, operation, target, expected preimage hash, rationale, evidence IDs, risk category and dependencies. Provide structured JSON plus Markdown report and unified diff. Distinguish no changes, no new input, unavailable sources and failed processing. Preserve evidence for removals without retaining raw secrets. Report projected context reduction as an estimate, not a guaranteed saving.

### 11. Implementation sequence

1. **Research and decisions:** verify official skill paths/invocations, native memory discovery/export interfaces, API pricing/capabilities/retention, naming collisions and provider SDKs. Document limitations and supported versions. Select package name and dependency policy.
2. **Core foundation:** build CLI, configuration, repository identity, authorization, secure state, run manifests, locking and deterministic dry-run. Establish test fixtures and CI first.
3. **Repository adapter:** recursive memory inventory, instructions/docs, git changes, hashes, watermarks, source provenance and relevant-code discovery.
4. **Agent adapters:** Claude Code, Codex and Copilot individually; fixtures for known versions, ambiguous repo mappings, unavailable sources and malformed transcripts. Document coverage honestly.
5. **Model layer:** structured prompts/schemas and provider-neutral transport; implement immediate mode first for debugging, then real batch lifecycle for both providers. Use mocks for routine tests.
6. **Consolidation and review:** deterministic orchestration, budget enforcement, evidence verification, diff generation, rejection tracking, stale detection, approved apply and rollback.
7. **Global integration:** thin skills, shell wrappers, installer/uninstaller, doctor, scheduler examples, WSL/Windows instructions; test invocation in all supported harnesses. No target repo changes to enable it.
8. **Hardening and pilot:** adversarial fixtures, cost and scale tests, cross-agent synthetic examples, controlled live API smoke tests only with explicit budget authorization. Pilot on a non-sensitive repo before broader use. Document measured limitations and remaining work.

### 12. Tests and acceptance criteria

Use deterministic CI gates, unit tests and integration tests with mocked providers. Live API tests are opt-in, bounded and never required for ordinary CI. Do not use an LLM as the sole judge of release readiness.

- Install once; invoke from two unrelated repos and nested directories using each supported harness and shell. No installation changes to target repos.
- Recursively discover `memory/`, including nested files, and handle missing/empty directories gracefully.
- Correctly associate sessions to repositories; demonstrate no leakage between similarly named repos, clones, worktrees or personal/work contexts.
- In synthetic fixtures, recognize cross-agent duplicates, stale references to deleted code, contradictions, missing lessons and repeated procedural work. Preserve uncertainty and approved intent. Test prompt output contracts with fixtures; separately evaluate semantic quality using human-reviewed examples.
- Demonstrate truthful partial coverage when vendor memories are inaccessible or formats change.
- Identical inputs/configuration produce equivalent request payloads and output contracts across modes; model outputs themselves need not be identical.
- Batch mode uses only batch endpoints for inference, survives restart, handles partial/out-of-order results, expiration, cancellation and duplicate collection without duplicate submissions.
- Immediate mode works without batch polling and checkpoints failures.
- No-change rerun makes zero model calls; one changed source processes only required deltas; changed prompt/schema/policy triggers appropriate invalidation.
- Cost cap blocks new paid work; no automatic synchronous fallback; unknown pricing handled safely.
- Inject malicious transcript text, path traversal, symlinks, secret fixtures and repo config privilege escalation; prove they cannot authorize transmission or writes.
- Validate evidence references and patches, reject stale or conflicting changes, preserve dirty working trees and require explicit approval. No automatic commit/push or native memory writes.
- Record acceptance/rejection and avoid recommending rejected actions again without new evidence. Maintain pending recommendations across restart.
- Provide readable reports, JSON manifests, dry-run inventory, doctor output and documentation covering installation, configuration, billing, retention, review, rollback and adapter limitations.

### 13. Deliverables and completion definition

Deliver source repository, package, two skills, installer/uninstaller, provider and source adapters, versioned prompts/schemas, deterministic tests and CI, documentation and sample configuration. Include a synthetic demonstration showing one repository dream that reconciles three agent sources and recursive shared memory, with a reviewable proposed patch. Demonstrate both transports using mocks and authorized live smoke tests where available. Clearly report unsupported harness versions and inaccessible memory sources; do not mark them complete merely because adapters exist.

Decisions left to the owner: standalone `dream` repo vs integration into `agent-context`; default provider and model IDs; budget; authorization policies and retention; whether to later enable supported native-memory writeback or scheduled collection. Defaults proposed here are conservative and configurable. This plan does not assume direct access to server-managed Copilot memory, nor that vendor-native dreaming features offer discounted batch routing. Verify current vendor documentation during implementation rather than relying on historical configuration examples.
