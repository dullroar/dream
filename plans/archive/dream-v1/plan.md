---
gist: "Read me when: you build or change the first version of the dream tool (CLI, adapters, providers, review and apply), or you need its design decisions."
---

# Plan: dream-v1

This file is the high-level plan. The detail is in `steps/`. The requirements are in `docs/requirements.md`. This plan changes the layout that the requirements suggest so that it agrees with `AGENTS.md`.

## Closeout

The plan closed on 2026-12-04 after all 51 steps recorded evidence. The [acceptance record](../../../docs/acceptance.md) lists the limits. This is not a production release.

## Approach

The Python program is the orchestrator. The skills only start it. No model decides the control flow, polls a batch or applies a change.

The work has these parts, in this order: research and owner decisions (operator), the core foundation, the source adapters, the model layer, the two transports, validation and review and apply, the installer and the documents, the hardening tests, the live checks (operator), and the acceptance record.

Both modes use the same requests. One module builds the requests and has no argument for the mode. The immediate mode comes first because it is easier to debug. The batch mode uses the same phases with another transport.

All routine tests use a fake provider. A step that needs the network, a credential, the real home directory or a judgment of real model output is an `operator` step with a record file.

## Decisions

1. **Standard library only.** The package has no dependency. Reasons: loop agents cannot install packages, the tool handles credentials and private text, and an install with no dependency is simple for each user. The provider modules call the official REST APIs with `urllib.request` through one injected transport class. They do not use the vendor SDKs. The research record for the providers confirms that this is practical for both providers.
2. **One package, fixed module names.** See the module table below. Each step owns its files. `cli.py` belongs to one step; each command is a module in `commands/`.
3. **State is outside every repository.** Configuration is in `userdirs.config_dir()`. The database and the run artifacts are in `userdirs.state_dir()`. The tool writes into a target repository only in `dream apply`.
4. **Identity is the local clone.** The key for authorization, watermarks and decisions is `clone_id`, a hash of the real path of the common Git directory. A remote name never joins two repositories.
5. **Default deny.** No data leaves the machine until the user authorizes the clone and the provider with `dream authorize`. A repository configuration file can only narrow.
6. **The model output is data.** The tool computes the action identifiers, the preimage hashes and the diffs. The tool applies changes only inside the allowed paths. Other proposals are recommendations.
7. **The installer copies files.** It does not make symbolic links. It never replaces a file that it did not install.
8. **Never from batch to standard.** There is no code path from the batch mode to a standard request.

## Module table

| Module in `src/dream/` | Purpose | Step |
| --- | --- | --- |
| `errors.py`, `userdirs.py`, `adapters/__init__.py` | Errors and exit codes, user directories, adapter loader. | skeleton (done) |
| `config.py` | Configuration and the narrow-only repository override. | 10 |
| `repo_identity.py` | Git root, HEAD, clone and worktree identity. | 11 |
| `state.py` | SQLite state store. | 12 |
| `locks.py` | Repository lock and collect lock. | 13 |
| `schema_check.py` | Small JSON Schema validator. | 14 |
| `records.py`, `adapters/base.py` | Record, coverage, adapter interface. | 15 |
| `pathsafe.py` | Path and symlink checks. | 16 |
| `redact.py` | Secret filter. | 17 |
| `policy.py` | Authorization. | 18 |
| `cli.py`, `commands/*.py` | Command grammar and command modules. | 19, then one step for each command |
| `adapters/repository_memory.py`, `git_history.py`, `documents.py` | Repository sources. | 20 to 22 |
| `adapters/claude_code.py`, `codex.py`, `copilot.py` | Agent sources. | 23 to 25 |
| `adapters/earlier_dreams.py`, `imported.py` | Earlier decisions, user exports. | 26, 27 |
| `snapshot.py`, `prepare.py` | Snapshot and delta; deduplicate, redact, chunk. | 28, 29 |
| `contracts.py`, `prompts/`, `schemas/` | Prompts and output schemas, with versions. | 30 |
| `providers/base.py`, `http.py`, `fake.py` | Provider interface, transport, fake provider. | 31 |
| `pricing.py`, `budget.py`, `data/pricing.toml` | Prices and the cost ceiling. | 32 |
| `request_builder.py` | Requests, the same for both modes. | 33 |
| `providers/openai.py`, `providers/anthropic.py` | Real providers. | 34, 35 |
| `engine.py` | Run and phase state machine, artifacts, manifest. | 36 |
| `phases.py`, `routing.py` | Phase logic and escalation routing. | 37 |
| `orchestrator.py` | Preflight, snapshot, prepare, early exit. | 38, 45 |
| `sync_runner.py`, `provider_select.py` | Immediate mode. | 39 |
| `batch_runner.py` | Batch mode. | 40 |
| `validation.py` | Checks of model output against the repository. | 41 |
| `review.py`, `decisions.py`, `apply.py`, `retention.py` | Report and patch, decisions, apply, purge. | 42 to 46 |
| `demo.py` | Synthetic demonstration. | 62 |

## Rules for all code steps

- Use only the standard library, Python 3.11 or later. Use `from __future__ import annotations`.
- Raise `DreamError` or a subclass from `dream.errors` for a failure that the user must see.
- Get directories from `dream.userdirs`. Tests set `DREAM_CONFIG_DIR` and `DREAM_STATE_DIR` to a temporary directory. An adapter takes the home directory from its context. No test reads or writes the real home.
- Run `git` with `subprocess` and a list of arguments. Never use a shell. Never run a command that comes from source text or from model output.
- No test uses the network. No test calls a model API.
- Do not write a secret-like string or a personal path in a tracked file. Build such a string at run time in the test.
- Product tests are `tests/test_dream_<area>.py` with `unittest`. They must pass on Linux and on Windows. Skip a test that needs a POSIX-only function with `unittest.skipUnless`.
- The gate of a step names the required tests. Write them with the exact names. Each test must check an observable result. A test with no assertion does not count.
- A test or a module must not read a file below `plans/`. That folder moves when the plan is archived.
- The `run()` function of a command module does the work of the command (for example `return execute(args, config)`). `tests/test_dream_cli.py` does not require a stub. A command step that leaves `run()` as a stub is not done.
- If a step needs a change in a file outside its `touches`, do not make the change. Set the step to `blocked` and name the file and the reason.

## Steps

| Step | Goal | Executor | Depends on |
| --- | --- | --- | --- |
| 01-research-harnesses | Verify how the three coding agents store skills, memories and sessions. | operator | none |
| 02-research-providers | Verify the OpenAI and Anthropic API facts: batch, limits, retention and prices. | operator | none |
| 03-owner-decisions | Record the decisions of the owner: provider, models, budget, policy and retention. | operator | 02-research-providers |
| 10-config | Load and validate the configuration. | agent | none |
| 11-repo-identity | Find the Git repository and give it a stable local identity. | agent | none |
| 12-state-store | Store runs, requests, decisions and watermarks in SQLite. | agent | none |
| 13-locks | Give one lock for each repository and one lock for collection. | agent | none |
| 14-schema-check | Validate JSON data against a small subset of JSON Schema. | agent | none |
| 15-records | Define the normalized record, the coverage report and the adapter interface. | agent | 14-schema-check |
| 16-path-safety | Check paths before any read or write. | agent | none |
| 17-redaction | Remove secrets and restricted files before any data leaves the machine. | agent | none |
| 18-policy | Deny cloud submission until the user authorizes the repository and the provider. | agent | 10-config, 11-repo-identity |
| 19-cli-grammar | Define the full command grammar and one module for each command. | agent | 10-config |
| 20-adapter-memory | Read the `memory/` folder of the repository, at all depths. | agent | 15-records, 16-path-safety |
| 21-adapter-git | Read the Git history since the last dream. | agent | 11-repo-identity, 15-records |
| 22-adapter-documents | Read the instructions, skills and documents of the repository. | agent | 15-records, 16-path-safety, 17-redaction |
| 23-adapter-claude-code | Read the Claude Code memories and sessions of one repository. | agent | 01-research-harnesses, 11-repo-identity, 15-records, 16-path-safety, 17-redaction |
| 24-adapter-codex | Read the Codex memories and sessions of one repository. | agent | 01-research-harnesses, 11-repo-identity, 15-records, 16-path-safety, 17-redaction |
| 25-adapter-copilot | Read the GitHub Copilot memories and sessions of one repository. | agent | 01-research-harnesses, 11-repo-identity, 15-records, 16-path-safety, 17-redaction |
| 26-adapter-earlier-dreams | Read the decisions of earlier dreams for the repository. | agent | 12-state-store, 15-records |
| 27-adapter-imported | Read an export file that the user supplies. | agent | 15-records, 16-path-safety, 17-redaction |
| 28-snapshot | Take a snapshot of all sources and find what changed since the last dream. | agent | 12-state-store, 20-adapter-memory, 21-adapter-git, 22-adapter-documents, 26-adapter-earlier-dreams |
| 29-prepare | Normalize, deduplicate, redact and chunk the records. | agent | 15-records, 17-redaction |
| 30-contracts | Write the versioned prompts and the output schemas. | agent | 14-schema-check |
| 31-provider-base | Define the provider interface, the HTTP transport and a fake provider. | agent | none |
| 32-pricing-budget | Estimate the cost and enforce the cost ceiling. | agent | 02-research-providers, 10-config, 12-state-store, 31-provider-base |
| 33-request-builder | Build the model requests from chunks, the same for both modes. | agent | 29-prepare, 30-contracts, 31-provider-base |
| 34-provider-openai | Implement the OpenAI provider. | agent | 02-research-providers, 31-provider-base |
| 35-provider-anthropic | Implement the Anthropic provider. | agent | 02-research-providers, 31-provider-base |
| 36-run-engine | Track a run and its phases as a state machine that survives a restart. | agent | 12-state-store, 13-locks |
| 37-phases | Run the extract, consolidate and critique phases over any transport. | agent | 30-contracts, 32-pricing-budget, 33-request-builder, 36-run-engine |
| 38-orchestrator | Run preflight, snapshot and prepare, and stop early when nothing changed. | agent | 13-locks, 18-policy, 28-snapshot, 29-prepare, 36-run-engine, 37-phases |
| 41-validation | Validate the model output against the real repository. | agent | 15-records, 16-path-safety, 30-contracts, 36-run-engine |
| 39-immediate-mode | Implement `dream-now`: the full pipeline with standard requests. | agent | 19-cli-grammar, 31-provider-base, 38-orchestrator, 41-validation |
| 40-batch-mode | Implement `dream`: submit, status, collect and cancel with the Batch API. | agent | 39-immediate-mode |
| 42-review | Write the report, the action manifest and the patch. | agent | 19-cli-grammar, 41-validation |
| 43-decisions | Remember approvals and rejections across runs. | agent | 12-state-store, 42-review |
| 44-apply | Apply approved actions after a new validation. | agent | 43-decisions |
| 45-incremental | Advance the watermarks correctly and prove that an unchanged repository costs nothing. | agent | 40-batch-mode, 43-decisions |
| 46-purge | Delete old local artifacts on request. | agent | 19-cli-grammar, 36-run-engine |
| 50-doctor | Implement `dream doctor`. | agent | 18-policy, 19-cli-grammar, 31-provider-base, 32-pricing-budget |
| 51-skills | Write the two thin skills. | agent | 01-research-harnesses, 19-cli-grammar |
| 52-installer | Write the installer and the uninstaller. | agent | 51-skills |
| 53-user-docs | Write the user documents and the sample configuration. | agent | 03-owner-decisions, 23-adapter-claude-code, 24-adapter-codex, 25-adapter-copilot, 40-batch-mode, 44-apply, 46-purge, 50-doctor, 52-installer |
| 60-adversarial | Prove that hostile input cannot cause a transmission or a write. | agent | 27-adapter-imported, 40-batch-mode, 44-apply |
| 61-isolation | Prove that no data crosses between repositories. | agent | 23-adapter-claude-code, 24-adapter-codex, 25-adapter-copilot, 39-immediate-mode |
| 62-demo | Build the synthetic demonstration. | agent | 23-adapter-claude-code, 24-adapter-codex, 25-adapter-copilot, 42-review, 39-immediate-mode |
| 70-live-smoke | Run one small live test for each provider, with an approved budget. | operator | 03-owner-decisions, 34-provider-openai, 35-provider-anthropic, 40-batch-mode, 62-demo |
| 71-harness-check | Install the tool and start both skills in each agent, in two repositories. | operator | 52-installer, 50-doctor |
| 72-pilot | Run a pilot dream on one repository that is not sensitive. | operator | 53-user-docs, 70-live-smoke, 71-harness-check |
| 80-acceptance | Write the acceptance record: one row of evidence for each criterion. | agent | 45-incremental, 60-adversarial, 61-isolation, 62-demo, 72-pilot |

## Parallelism

- Steps 01 and 02 (the research records) are done. Step 03 (owner decisions) is an operator step that only step 53 and step 70 wait for.
- Steps 10 to 17, 31 and 36 have no shared files. They can run at the same time after their dependencies.
- Steps 20 to 27 each own one adapter module and its fixtures. They can run at the same time.
- Steps 34 and 35 can run at the same time.
- Each command module in `commands/` belongs to one step, so that the command steps do not meet in `cli.py`.
- Steps 53, 62 and 80 change `docs/README.md`. They cannot run at the same time. Their `touches` show this to the driver.
- Step 52 is the only step that adds scripts, so that only one step changes `scripts/AGENTS.md`.

## Risks

- **A vendor changes a storage format or an API.** All format knowledge is in one adapter or one provider module. The research records carry the date. An adapter reports `failed` for a format that it does not know.
- **A research record is wrong or not complete.** The code steps must not use facts from memory. They set `blocked` and name the missing fact. Step 70 compares the real APIs with the record.
- **A gate passes and the work is weak.** Each gate names the required tests. Steps 60 and 61 are test-only steps that attack the result of earlier steps. Step 80 needs evidence for each criterion. The check of the loop is still thin: before the owner merges, a session with a clean clone must run the gate, the demonstration and the installer in a temporary home, and read the diff.
- **A test-only step finds a defect in another module.** The step sets `blocked`. The operator adds a correction step with the module in its `touches`.
- **Windows.** The `tests` workflow runs the product tests on Windows. A local run cannot find Windows defects. Push the plan branch early so that CI runs.
- **Cost.** No loop step spends API money. Only step 70 and step 72 do, and the owner runs them with a budget.
- **Prompt injection that stays in memory.** Source text and model output are data. The tool writes nothing without an approval of the user. Step 60 tests this.
- **Semantic quality.** Tests prove the contracts and the pipeline. They do not prove that a real model gives good proposals. Step 72 (the pilot) is the human check.
