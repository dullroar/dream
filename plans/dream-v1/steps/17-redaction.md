---
id: 17-redaction
status: done
depends_on: []
touches:
  - src/dream/redact.py
  - tests/test_dream_redact.py
  - plans/dream-v1/steps/17-redaction.md
lane: none
gate: bash scripts/gate.sh test_dream_redact.RedactTests.test_secret_removed_and_counted test_dream_redact.RedactTests.test_env_file_excluded test_dream_redact.RedactTests.test_report_has_no_secret_value test_dream_redact.RedactTests.test_strict_mode_fails_closed test_dream_redact.RedactTests.test_same_input_same_output
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step passed (128 tests OK, 2 skipped; the 5 named tests OK; context checks ok; secret guard 0 findings; gate ok)."
---

# Remove secrets and restricted files before any data leaves the machine

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/redact.py`: function `is_restricted_path(path)`: true for `.env`, `.env.*` (not `.env.example`), `*.pem`, `*.key`, `id_rsa*`, `*.pfx`, `*.p12`, `credentials*.json`, `auth.json`, `.netrc`, `.npmrc`, `.pypirc`.
- Function `redact(text)` returns `(clean_text, findings)`. Replace each secret-like value with `[REDACTED:<kind>]`. Kinds: private key block, provider API key patterns, GitHub token patterns, AWS access key pattern, bearer token, password assignment, long high-entropy string after a key-like name.
- A finding has the kind, the line number and a fingerprint (first 8 hexadecimal characters of a SHA-256). A finding never has the value.
- Function `classify(text, strict)`: in strict mode, a text with a finding is excluded completely and is not redacted. This is the fail-closed behavior.
- The output is deterministic. The same input gives the same output.
- Redaction is defense in depth. The docstring of the module says that it does not prove that data is safe.
- In the tests, build each secret-like string at run time from parts. Do not write a complete secret-like string in a tracked file.

## Required tests

Write these tests in `tests/test_dream_redact.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_redact.RedactTests.test_secret_removed_and_counted`
- `test_dream_redact.RedactTests.test_env_file_excluded`
- `test_dream_redact.RedactTests.test_report_has_no_secret_value`
- `test_dream_redact.RedactTests.test_strict_mode_fails_closed`
- `test_dream_redact.RedactTests.test_same_input_same_output`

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

(none)
