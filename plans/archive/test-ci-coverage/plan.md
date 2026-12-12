---
gist: "Read me when: you need to shorten the dream test gate and preserve coverage."
---

# Dream workflow and cross-platform tests

Reduce repeated parsing, fixture construction and equivalent assertions where the measurements support it. Preserve the existing full test and release paths. The [goal](goal.md) specifies what must pass.

## Baseline at 36e121b1f9fda11376be14bce8739f42dcc944dc

Default branch `main`. These entries come from the tracked tree. Confirm branch protection, exact checks, timings and the complete local inventory in step 01.

- [.github/workflows/context.yml](../../../.github/workflows/context.yml) runs on pull_request, push, workflow_dispatch with jobs context. Entry points include `python3 scripts/secret_guard.py --tracked`, `python3 scripts/secret_guard.py --range "$BASE_SHA..$HEAD_SHA"`, `python3 scripts/plan_preflight.py --all`.
- [.github/workflows/tests.yml](../../../.github/workflows/tests.yml) runs on pull_request, push, workflow_dispatch with jobs tests (${{ matrix.os }}). Entry points include `python -m unittest discover -s tests -p "test_dream_*.py" -v`.

Profile `python -m unittest discover -s tests -p "test_dream_*.py" -v` by adapter and workflow. Start with config and JSON contract reads, workspace metadata and repeated synthetic Claude, Codex and Copilot session trees. Compare CLI smoke and acceptance setup with adapter fixtures and share immutable fixture input where appropriate.

Keep the Linux and Windows matrix, ambiguity and corrupt-session handling, privacy filters, plan transaction and rollback cases and model stubs. Retain separate adapter assertions even when they share a fixture or target the same normalized output.

## Steps

| Step | Evidence | Depends on |
| --- | --- | --- |
| [01-baseline](steps/01-baseline.md) | Test inventory, timing and candidate duplicate list | None |
| [02-reuse](steps/02-reuse.md) | Assertion map, parser counts and fixture isolation | 01-baseline |
| [03-guidance](steps/03-guidance.md) | Maintenance instructions and review decisions | 02-reuse |
| [04-verify](steps/04-verify.md) | Coverage, workflow parity and full gate results | 03-guidance |

## References

- [Ralph runner efficiency](https://github.com/dullroar/ralph-looper/pull/29) and [template efficiency](https://github.com/dullroar/repo-template/pull/13) show fixture reuse, full discovery and verification on the exact candidate.
- [LOS performance](https://github.com/dullroar/reg-driven-los-poc/pull/12) describes the baseline, assertion map and common gate. `compliance_poc` local commit `94da1e6b6530eb492391865dff952a411560dfc6` is the source prototype for counting parses, protecting mutations and refreshing changed input.
- [Ralph review workflow](https://github.com/dullroar/ralph-looper/pull/28) and [template guidance](https://github.com/dullroar/repo-template/pull/12) describe the implementation order, fresh review, decisions and shortcut log.
