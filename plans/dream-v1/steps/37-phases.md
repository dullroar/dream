---
id: 37-phases
status: pending
depends_on: [30-contracts, 32-pricing-budget, 33-request-builder, 36-run-engine]
touches:
  - src/dream/phases.py
  - src/dream/routing.py
  - tests/test_dream_phases.py
  - plans/dream-v1/steps/37-phases.md
lane: none
gate: bash scripts/gate.sh test_dream_phases.PhaseTests.test_extract_one_request_per_chunk test_dream_phases.PhaseTests.test_escalation_by_criteria test_dream_phases.PhaseTests.test_same_model_for_all_phases test_dream_phases.PhaseTests.test_budget_checked_before_each_phase test_dream_phases.PhaseTests.test_critique_is_optional test_dream_phases.PhaseTests.test_retry_only_failed_retryable test_dream_phases.PhaseTests.test_retry_limit test_dream_phases.PhaseTests.test_invalid_output_is_failed_request
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Run the extract, consolidate and critique phases over any transport

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/routing.py`: function `needs_stronger_model(candidate_group, config)`. It is deterministic. It returns true when the group has a conflict between sources, a candidate with no evidence identifier that resolves, more candidates than `max_candidates_per_request`, or a proposed operation in `high_risk_actions`. If the configuration gives the same model for all phases, all groups use that model.
- `src/dream/phases.py`: for each phase, three functions with no knowledge of the transport: `plan_<phase>(run)` builds and stores the requests; `accept_results(run, phase, results)` matches results by `request_id`, parses each with `contracts.parse_output`, stores them and records the actual cost; `phase_complete(run, phase)` says if all requests have a final state.
- A result whose text does not match the schema is a failed request. It is not repaired and not guessed.
- `retry_set(run, phase)` returns only the requests that failed with `retryable` true and that have attempts left. Call `budget.check` for the retry set.
- Call `budget.check` with the estimate of the whole phase before the phase is sent. This happens for each paid phase.
- The critique phase runs only when the configuration turns it on. Its estimated cost is part of the first estimate that the user sees.
- Group the candidates for consolidation by target path and by shared evidence, in sorted order, so that the groups are deterministic.

## Required tests

Write these tests in `tests/test_dream_phases.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_phases.PhaseTests.test_extract_one_request_per_chunk`
- `test_dream_phases.PhaseTests.test_escalation_by_criteria`
- `test_dream_phases.PhaseTests.test_same_model_for_all_phases`
- `test_dream_phases.PhaseTests.test_budget_checked_before_each_phase`
- `test_dream_phases.PhaseTests.test_critique_is_optional`
- `test_dream_phases.PhaseTests.test_retry_only_failed_retryable`
- `test_dream_phases.PhaseTests.test_retry_limit`
- `test_dream_phases.PhaseTests.test_invalid_output_is_failed_request`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `30-contracts`: write the versioned prompts and the output schemas.
- `32-pricing-budget`: estimate the cost and enforce the cost ceiling.
- `33-request-builder`: build the model requests from chunks, the same for both modes.
- `36-run-engine`: track a run and its phases as a state machine that survives a restart.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
