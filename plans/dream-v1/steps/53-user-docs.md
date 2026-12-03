---
id: 53-user-docs
status: done
depends_on: [03-owner-decisions, 23-adapter-claude-code, 24-adapter-codex, 25-adapter-copilot, 40-batch-mode, 44-apply, 46-purge, 50-doctor, 52-installer]
touches:
  - docs/install.md
  - docs/configuration.md
  - docs/sample-config.toml
  - docs/billing-and-retention.md
  - docs/review-and-rollback.md
  - docs/adapter-limits.md
  - docs/scheduler.md
  - docs/README.md
  - README.md
  - tests/test_dream_docs.py
  - plans/dream-v1/steps/53-user-docs.md
lane: none
gate: bash scripts/gate.sh test_dream_docs.DocsTests.test_sample_config_loads test_dream_docs.DocsTests.test_each_document_exists_and_is_indexed test_dream_docs.DocsTests.test_documents_name_the_required_topics
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: bash scripts/gate.sh test_dream_docs.DocsTests.test_sample_config_loads test_dream_docs.DocsTests.test_each_document_exists_and_is_indexed test_dream_docs.DocsTests.test_documents_name_the_required_topics -> gate ok (all product tests pass, 3 named tests pass)"
---

# Write the user documents and the sample configuration

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `docs/sample-config.toml`: a complete configuration with the decisions from `plans/dream-v1/records/decisions.md`. The test loads it with `dream.config`.
- `docs/install.md`: install, uninstall, the skill names in each agent, WSL and Windows. State that a Windows install and a WSL install have separate homes and separate session stores.
- `docs/configuration.md`: each key, the authorization command, the rule that a repository file can only narrow.
- `docs/billing-and-retention.md`: API use is billed separately from an agent subscription; the batch price; the cost ceiling; what the tool sends, stores and deletes; that cancel does not delete data at the provider; the check for approval of the organization before a work repository is authorized.
- `docs/review-and-rollback.md`: review, approve, reject, apply, stale runs, rollback.
- `docs/adapter-limits.md`: for each adapter, what it reads, what it cannot read and the format versions it knows. Use the real coverage of the adapters. Do not call a source complete because an adapter exists.
- `docs/scheduler.md`: an example `cron` line and an example Windows Task Scheduler command for `dream collect --all`. State that the installer does not enable them.
- Add each file to `docs/README.md`. Change the status line in `README.md`.
- The test does not read a file below `plans/`: that folder moves when the plan is archived.

## Required tests

Write these tests in `tests/test_dream_docs.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_docs.DocsTests.test_sample_config_loads`
- `test_dream_docs.DocsTests.test_each_document_exists_and_is_indexed`
- `test_dream_docs.DocsTests.test_documents_name_the_required_topics`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `03-owner-decisions`: record the decisions of the owner: provider, models, budget, policy and retention.
- `23-adapter-claude-code`: read the Claude Code memories and sessions of one repository.
- `24-adapter-codex`: read the Codex memories and sessions of one repository.
- `25-adapter-copilot`: read the GitHub Copilot memories and sessions of one repository.
- `40-batch-mode`: implement `dream`: submit, status, collect and cancel with the Batch API.
- `44-apply`: apply approved actions after a new validation.
- `46-purge`: delete old local artifacts on request.
- `50-doctor`: implement `dream doctor`.
- `52-installer`: write the installer and the uninstaller.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

Done. Notes for later steps:

- With status `pending`, the check `plans.graph.touch-overlap` failed: steps 53 and 62 were both ready and both touch `docs/README.md`. The overlap ends when 53 is `done`.
- The owner decision "critique phase off" has no configuration key in this version. The orchestrator default runs the critique phase. `docs/configuration.md` states this gap.
- The owner decision "refuse `work`" is not enforced in code. `policy.py` accepts `--classification work`. `docs/billing-and-retention.md` tells the user not to use it.
- There is no Windows installer. `docs/install.md` gives manual steps. Step 71 must verify the Windows skill paths.
