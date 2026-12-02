---
id: 10-config
status: done
depends_on: []
touches:
  - src/dream/config.py
  - tests/test_dream_config.py
  - plans/dream-v1/steps/10-config.md
lane: none
gate: bash scripts/gate.sh test_dream_config.ConfigTests.test_defaults test_dream_config.ConfigTests.test_repo_config_cannot_widen test_dream_config.ConfigTests.test_unknown_key_rejected test_dream_config.ConfigTests.test_model_must_be_configured
claimed_by: ""
claimed_at: ""
evidence: "bash scripts/gate.sh test_dream_config.ConfigTests.test_defaults test_dream_config.ConfigTests.test_repo_config_cannot_widen test_dream_config.ConfigTests.test_unknown_key_rejected test_dream_config.ConfigTests.test_model_must_be_configured: gate ok, 51 tests pass, 2 skipped. 2026-12-02."
---

# Load and validate the configuration

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/config.py`: read `config.toml` from `userdirs.config_dir()` with `tomllib`. A missing file gives the defaults.
- Sections and keys: use the example in section 8 of `docs/requirements.md`. Add `[limits]` (`max_input_tokens`, `max_output_tokens`, `max_batch_requests`, `max_retries`), `[retention]` (`artifact_days`) and `[escalation]` (`on_conflict`, `on_missing_evidence`, `max_candidates_per_request`, `high_risk_actions`).
- Return a frozen dataclass tree. Reject an unknown key and a wrong type with `UsageError`. The message names the key.
- The default model values are empty. A function `require_models(config)` raises `UsageError` when a model is not set. Do not put a real model identifier in the code.
- `merge_repo_config(user_config, repo_config_path)`: read an optional `.dream.toml` at the root of the target repository. The repository file is not trusted. It can only narrow: set a source to `false`, lower a limit or a budget, set a safety flag to the safer value. If it tries to widen a value, keep the user value and return a warning for that key. It can never set the provider, a model, an authorization or `allow_synchronous_fallback`.
- `allow_synchronous_fallback = true` is rejected in all files. The tool never changes from batch to standard requests.

## Required tests

Write these tests in `tests/test_dream_config.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_config.ConfigTests.test_defaults`
- `test_dream_config.ConfigTests.test_repo_config_cannot_widen`
- `test_dream_config.ConfigTests.test_unknown_key_rejected`
- `test_dream_config.ConfigTests.test_model_must_be_configured`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- The repository skeleton: `src/dream/errors.py`, `src/dream/userdirs.py`, `src/dream/adapters/__init__.py`, `scripts/gate.sh`.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

The step is complete. These notes are for the later steps.

- `merge_repo_config` returns a tuple: the new configuration and a list of warnings.
- A repository file can make the escalation rules stricter only: set a flag to `true`, lower `max_candidates_per_request`, add entries to `high_risk_actions`.
- An unknown key or a wrong type in the repository file raises `UsageError`, the same as in the user file.
- The configuration has no key that turns on the critique phase. Step 37 needs one. That step must add the key to `src/dream/config.py`, or the operator must add a correction step.
