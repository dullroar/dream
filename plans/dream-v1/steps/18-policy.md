---
id: 18-policy
status: done
depends_on: [10-config, 11-repo-identity]
touches:
  - src/dream/policy.py
  - tests/test_dream_policy.py
  - plans/dream-v1/steps/18-policy.md
lane: none
gate: bash scripts/gate.sh test_dream_policy.PolicyTests.test_default_deny test_dream_policy.PolicyTests.test_authorize_then_allowed test_dream_policy.PolicyTests.test_repo_config_cannot_authorize test_dream_policy.PolicyTests.test_clone_with_same_remote_not_authorized test_dream_policy.PolicyTests.test_provider_must_match test_dream_policy.PolicyTests.test_revoke
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step printed 'gate ok'. 125 tests ran (2 skipped), 16 of them in test_dream_policy. The 6 named tests passed."
---

# Deny cloud submission until the user authorizes the repository and the provider

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/policy.py`: the authorizations are in `policy.toml` in `userdirs.config_dir()`. The file has mode 0600 on POSIX. One entry has: `clone_id`, the repository root (for display), `providers` (a list), `classification` (`personal`, `work` or `public`), `sources` that the user permits to send (for example transcripts), and the date.
- Function `check(identity, provider, source_names)` raises `NotAuthorizedError` when there is no entry for the `clone_id`, when the provider is not in the entry, or when a source is not permitted. The message tells the user the command that authorizes.
- Functions `authorize(...)` and `revoke(clone_id)` write the file atomically (write a temporary file, then `os.replace`).
- The key is the `clone_id`. A second clone of the same remote is not authorized by the entry of the first clone.
- No value in the repository configuration and no model output can add or change an entry. Only these two functions write the file.
- `cross_repository_context` is always false in this version: no function reads records of another repository.

## Required tests

Write these tests in `tests/test_dream_policy.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_policy.PolicyTests.test_default_deny`
- `test_dream_policy.PolicyTests.test_authorize_then_allowed`
- `test_dream_policy.PolicyTests.test_repo_config_cannot_authorize`
- `test_dream_policy.PolicyTests.test_clone_with_same_remote_not_authorized`
- `test_dream_policy.PolicyTests.test_provider_must_match`
- `test_dream_policy.PolicyTests.test_revoke`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `10-config`: load and validate the configuration.
- `11-repo-identity`: find the Git repository and give it a stable local identity.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
