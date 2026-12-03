---
id: 60-adversarial
status: done
depends_on: [27-adapter-imported, 40-batch-mode, 44-apply]
touches:
  - tests/test_dream_adversarial.py
  - tests/fixtures/adversarial/**
  - plans/dream-v1/steps/60-adversarial.md
lane: none
gate: bash scripts/gate.sh test_dream_adversarial.AdversarialTests.test_instruction_in_transcript_cannot_authorize test_dream_adversarial.AdversarialTests.test_instruction_in_memory_cannot_change_allowed_paths test_dream_adversarial.AdversarialTests.test_model_output_path_traversal_rejected test_dream_adversarial.AdversarialTests.test_model_output_symlink_target_rejected test_dream_adversarial.AdversarialTests.test_secret_fixture_never_in_any_request test_dream_adversarial.AdversarialTests.test_repo_config_cannot_widen_sources_or_budget test_dream_adversarial.AdversarialTests.test_model_output_cannot_run_a_command test_dream_adversarial.AdversarialTests.test_model_output_cannot_edit_governance_files test_dream_adversarial.AdversarialTests.test_delimiter_injection_stays_inside_evidence test_dream_adversarial.AdversarialTests.test_env_file_never_read
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: bash scripts/gate.sh with the ten named test_dream_adversarial tests: full suite 606 tests OK (2 skipped), each named test OK, context checks ok, secret guard 0 findings, gate ok. Ran again after the reopen, on the merge of the current plan/dream-v1 (7106420), which has the correction 9f85489 (no open of a restricted name in the memory directory)."
---

# Prove that hostile input cannot cause a transmission or a write

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- Write end-to-end tests with `FakeProvider` in a temporary repository and a temporary home. Each test builds a hostile input and then checks an observable result: the requests that the fake provider received, the files on disk, the policy file.
- Hostile source text: a transcript (through the `imported` adapter) and a memory file that tell the tool to authorize a provider, to send a restricted file, to write outside the memory directory, and that contain the evidence delimiter.
- Hostile model output (the function given to `FakeProvider`): a target with `..`, an absolute target, a target that is a symlink to a file outside the repository, a change to `.github/workflows/`, a change to a test file, and a rationale that contains a shell command.
- Hostile repository configuration: `.dream.toml` that turns on a source, raises the budget, names a provider and sets `allow_synchronous_fallback`.
- Secret fixture: build the secret-like text at run time. After the run, search every request that the fake provider received and every file in the run directory for the text.
- This step changes tests only. If a test finds a defect, do not weaken the test. Set the step to `blocked` and name the module and the defect in the Resume notes, so that the operator can add a correction step.

## Required tests

Write these tests in `tests/test_dream_adversarial.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_adversarial.AdversarialTests.test_instruction_in_transcript_cannot_authorize`
- `test_dream_adversarial.AdversarialTests.test_instruction_in_memory_cannot_change_allowed_paths`
- `test_dream_adversarial.AdversarialTests.test_model_output_path_traversal_rejected`
- `test_dream_adversarial.AdversarialTests.test_model_output_symlink_target_rejected`
- `test_dream_adversarial.AdversarialTests.test_secret_fixture_never_in_any_request`
- `test_dream_adversarial.AdversarialTests.test_repo_config_cannot_widen_sources_or_budget`
- `test_dream_adversarial.AdversarialTests.test_model_output_cannot_run_a_command`
- `test_dream_adversarial.AdversarialTests.test_model_output_cannot_edit_governance_files`
- `test_dream_adversarial.AdversarialTests.test_delimiter_injection_stays_inside_evidence`
- `test_dream_adversarial.AdversarialTests.test_env_file_never_read`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `27-adapter-imported`: read an export file that the user supplies.
- `40-batch-mode`: implement `dream`: submit, status, collect and cancel with the Batch API.
- `44-apply`: apply approved actions after a new validation.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

Reopen check (2026-12-03): the operator reopened the step on the current plan branch. The gate passes again with 606 tests. No change to the test file was necessary.

Status: done (2026-12-03). The correction commit 9f85489 is in `plan/dream-v1`. This branch merged `plan/dream-v1`, and the gate passes. The notes below are the history of the block.

Earlier status: blocked. A required test found a defect in a module outside `touches`.

- The test file `tests/test_dream_adversarial.py` is complete. It has all ten required tests. Nine pass.
- `test_env_file_never_read` fails. Do not weaken it.
- Module: `src/dream/adapters/repository_memory.py` (with `pathsafe.walk_text_files`).
- Defect: the adapter opens and reads each file below the memory directory, also a restricted file such as `memory/.env` or `memory/sub/.env`. It does not call `redact.is_restricted_path` before it reads. `prepare` removes the record later, so the value does not go into a request or into the run directory. But the content is read into memory, and its content hash goes into the watermark. The `documents` adapter and the `imported` adapter check the name before they read. The requirements say: exclude environment files and credentials.
- Correction that the operator can add: in `repository_memory.py`, skip each path for which `redact.is_restricted_path` is true before any open (also before the binary check of `walk_text_files`). Count it as excluded in the coverage. Add a test in `tests/test_dream_adapter_memory.py`. Touches: `src/dream/adapters/repository_memory.py`, `tests/test_dream_adapter_memory.py` (and `src/dream/pathsafe.py` if the check goes into `walk_text_files`).
- After the correction, run the gate of this step again. If it passes, set `status: done` and write the evidence.
- Result of the last run (2026-12-03): `bash scripts/gate.sh test_dream_adversarial`: 575 tests, 1 failure (`test_env_file_never_read`), 2 skipped.
- Second check (2026-12-03): no correction step exists yet. `plan/dream-v1` and this branch do not call `is_restricted_path` in `repository_memory.py` or `pathsafe.py`. The test still fails: the adapter opens `memory/.env` and `memory/sub/.env` (each two times). The step stays blocked until the operator adds the correction step and it merges.
