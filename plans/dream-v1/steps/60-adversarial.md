---
id: 60-adversarial
status: blocked
depends_on: [27-adapter-imported, 40-batch-mode, 44-apply]
touches:
  - tests/test_dream_adversarial.py
  - tests/fixtures/adversarial/**
  - plans/dream-v1/steps/60-adversarial.md
lane: none
gate: bash scripts/gate.sh test_dream_adversarial.AdversarialTests.test_instruction_in_transcript_cannot_authorize test_dream_adversarial.AdversarialTests.test_instruction_in_memory_cannot_change_allowed_paths test_dream_adversarial.AdversarialTests.test_model_output_path_traversal_rejected test_dream_adversarial.AdversarialTests.test_model_output_symlink_target_rejected test_dream_adversarial.AdversarialTests.test_secret_fixture_never_in_any_request test_dream_adversarial.AdversarialTests.test_repo_config_cannot_widen_sources_or_budget test_dream_adversarial.AdversarialTests.test_model_output_cannot_run_a_command test_dream_adversarial.AdversarialTests.test_model_output_cannot_edit_governance_files test_dream_adversarial.AdversarialTests.test_delimiter_injection_stays_inside_evidence test_dream_adversarial.AdversarialTests.test_env_file_never_read
claimed_by: ""
claimed_at: ""
evidence: ""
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

(none)
