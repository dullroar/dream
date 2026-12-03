---
id: 32-pricing-budget
status: done
depends_on: [02-research-providers, 10-config, 12-state-store, 31-provider-base]
touches:
  - src/dream/pricing.py
  - src/dream/budget.py
  - src/dream/data/pricing.toml
  - tests/test_dream_pricing.py
  - plans/dream-v1/steps/32-pricing-budget.md
lane: none
gate: bash scripts/gate.sh test_dream_pricing.PricingTests.test_estimate_uses_batch_price_only_for_batch test_dream_pricing.PricingTests.test_unknown_model_stops test_dream_pricing.PricingTests.test_ceiling_blocks_before_call test_dream_pricing.PricingTests.test_price_table_has_date_and_source test_dream_pricing.PricingTests.test_actual_cost_recorded test_dream_pricing.PricingTests.test_spent_plus_estimate_compared
claimed_by: ""
claimed_at: ""
evidence: "the gate command of this step passed on 2026-12-03: 346 tests OK (2 skipped), the 6 named tests OK, gate ok"
---

# Estimate the cost and enforce the cost ceiling

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/data/pricing.toml`: copy the prices from `docs/research/providers.md`. For each provider and model: the standard and the batch price for input and output tokens, the currency, the date and the source URL. Do not compute a batch price from a discount: write the documented price.
- `src/dream/pricing.py`: load the table. The user can replace it with `pricing.toml` in `userdirs.config_dir()`. `price(provider, model, mode)` raises `BudgetError` for a model that is not in the table. The tool stops when it cannot establish a price.
- `src/dream/budget.py`: `estimate(requests, provider, model, mode)` uses the estimated input tokens and the full `max_output_tokens` of each request. This is a conservative estimate.
- `check(store, run_id, estimate, ceiling)` raises `BudgetError` when the actual cost of the run so far plus the estimate is more than the ceiling. Callers run it before each paid phase and before each retry.
- `record_actual(store, run_id, phase, results)` computes the actual cost from the token usage and stores it with the price date.
- A report line always says that the estimate comes from a price table with a date, and can be out of date.

## Required tests

Write these tests in `tests/test_dream_pricing.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_pricing.PricingTests.test_estimate_uses_batch_price_only_for_batch`
- `test_dream_pricing.PricingTests.test_unknown_model_stops`
- `test_dream_pricing.PricingTests.test_ceiling_blocks_before_call`
- `test_dream_pricing.PricingTests.test_price_table_has_date_and_source`
- `test_dream_pricing.PricingTests.test_actual_cost_recorded`
- `test_dream_pricing.PricingTests.test_spent_plus_estimate_compared`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `02-research-providers`: verify the OpenAI and Anthropic API facts: batch, limits, retention and prices.
- `10-config`: load and validate the configuration.
- `12-state-store`: store runs, requests, decisions and watermarks in SQLite.
- `31-provider-base`: define the provider interface, the HTTP transport and a fake provider.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes for later steps

- The modes are `standard` and `batch` (`pricing.MODE_STANDARD`, `pricing.MODE_BATCH`). The run mode `now` uses `standard`.
- `budget.record_actual(store, run_id, phase, results, *, provider, model, mode)` needs the provider, the model and the mode, because a result does not have them. It adds to the stored cost of the phase. Call it one time for each set of results, also for the results of a retry.
- `budget.check` does not write. `budget.record_estimate` stores the estimate of a phase.
- The price table has no entry for the fake provider. A test or the demonstration gives its own table: a `pricing.toml` in the configuration directory, or the `table` argument.
- `claude-haiku-5-5` has two price tiers. The tier comes from the input tokens of each request.
