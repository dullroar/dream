---
id: 04-verify
status: done
depends_on: [03-guidance]
touches:
  - "plans/test-ci-coverage/records/verification.md"
lane: none
gate: "test -s plans/test-ci-coverage/records/verification.md && python3 scripts/plan_preflight.py --all && git diff --check && python3 -m unittest discover -s tests -p \"test_dream_*.py\" -v"
requirements: [R4]
evidence: "Paired Linux gates passed six times with identical 637 IDs and no skips. Hosted Dream PR #7 head 8f578ff passed context and both 596-test platform jobs, including the same 15 Windows skips and a controls-report artifact. Exact archive CI required before merge."
---

# Prove coverage and pipeline parity

Run the baseline's complete command inventory and compare executions, coverage if measured, skips, outcomes, subtests, required check contexts and all mapped assertions. Check that every old assertion retains an owner, and prove critical regressions go red with independent scratch mutations. Compare three paired full-gate timings under the same configuration and report the median, spread and variance limits. Keep measurements as evidence for each platform measured. Avoid extrapolating local timing to a hosted runner.

Check the hosted PR candidate and latest attempts against the recorded base, head, checkout SHA, repository, workflow and named successful jobs. Verify equivalent branch push, tag, dispatch, schedule and release wiring where applicable. Keep action pins, permissions, job conditions, matrix, artifacts and deployment semantics. Treat approval and publication as operator actions. If the implementation requires a different CI or evidence contract, record the gap and resolve it with the owner before declaring the plan done. Archive the completed plan according to repository practice after the records and gates are verified.
