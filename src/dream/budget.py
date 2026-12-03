"""The cost estimate, the cost ceiling and the record of the actual cost.

Callers use this module in this order, for each paid phase and for each retry:

1. `estimate(...)` gives a conservative estimate for the requests.
2. `check(...)` raises `BudgetError` when the actual cost of the run so far plus the
   estimate is more than the ceiling. Call it before the provider call.
3. `record_actual(...)` adds the actual cost of the results to the state store.

The ceiling is in US dollars (`budget.max_cost_usd` in the configuration).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from dream import pricing
from dream.errors import BudgetError
from dream.prepare import estimate_tokens
from dream.providers.base import ModelRequest, ModelResult

CEILING_CURRENCY = "USD"


@dataclass(frozen=True)
class Estimate:
    """A conservative estimate of the cost of a set of requests."""

    amount: float
    currency: str
    provider: str
    model: str
    mode: str
    requests: int
    input_tokens: int
    output_tokens: int
    price_date: str
    price_source: str

    def report_line(self) -> str:
        """One line for a report. It always gives the date and the limits of the estimate."""
        return (
            f"Estimated cost: {self.amount:.4f} {self.currency} for {self.requests} request(s) "
            f"to {self.provider} {self.model} ({self.mode}). "
            + price_note(self.price_date, self.price_source)
        )


@dataclass(frozen=True)
class Actual:
    """The actual cost of a set of results, from the token usage that the provider reported."""

    amount: float
    currency: str
    input_tokens: int
    output_tokens: int
    price_date: str
    price_source: str
    phase_total: float

    def report_line(self) -> str:
        """One line for a report. It always gives the date and the limits of the prices."""
        return (
            f"Actual cost from the token usage: {self.amount:.4f} {self.currency}. "
            + price_note(self.price_date, self.price_source)
        )


def price_note(price_date: str, price_source: str) -> str:
    """The sentence that each cost line in a report must have."""
    return (
        f"This amount comes from a price table with the date {price_date} "
        f"(source: {price_source}). The table can be out of date. "
        "The invoice of the provider is the correct amount."
    )


def request_input_tokens(request: ModelRequest) -> int:
    """An estimate of the input tokens of one request: instructions, content and schema."""
    tokens = estimate_tokens(request.system) + estimate_tokens(request.user)
    if request.schema is not None:
        tokens += estimate_tokens(json.dumps(request.schema, sort_keys=True))
    return tokens


def estimate(
    requests: Sequence[ModelRequest],
    provider: str,
    model: str,
    mode: str,
    table: pricing.PriceTable | None = None,
) -> Estimate:
    """Estimate the cost of the requests.

    The estimate uses the estimated input tokens and the full `max_output_tokens` of
    each request. Thus the estimate is conservative. The batch price applies only when
    `mode` is `batch`. A model that is not in the price table raises `BudgetError`.
    """
    table = table if table is not None else pricing.load_table()
    # Get the price first, so that an unknown model stops also with no request.
    base = table.price(provider, model, mode)
    amount = 0.0
    input_total = 0
    output_total = 0
    for request in requests:
        if request.model != model:
            raise BudgetError(
                f"cannot establish a price: the request {request.request_id} is for the model "
                f"{request.model!r}, and the estimate is for the model {model!r}"
            )
        input_tokens = request_input_tokens(request)
        output_tokens = request.max_output_tokens
        amount += table.price(provider, model, mode, input_tokens).cost(input_tokens, output_tokens)
        input_total += input_tokens
        output_total += output_tokens
    return Estimate(
        amount=amount,
        currency=base.currency,
        provider=provider,
        model=model,
        mode=mode,
        requests=len(requests),
        input_tokens=input_total,
        output_tokens=output_total,
        price_date=base.date,
        price_source=base.source,
    )


def spent(store: Any, run_id: str) -> float:
    """The actual cost of the run so far, from the state store, in US dollars."""
    total = 0.0
    for row in store.list_costs(run_id):
        if row["actual"] is None:
            continue
        if row["currency"] != CEILING_CURRENCY:
            raise BudgetError(
                f"cannot compare the cost with the ceiling: the phase {row['phase']} has a cost "
                f"in {row['currency']}, and the ceiling is in {CEILING_CURRENCY}"
            )
        total += row["actual"]
    return total


def check(store: Any, run_id: str, estimate: Estimate, ceiling: float) -> None:
    """Raise `BudgetError` when the cost so far plus the estimate is more than the ceiling.

    Call this function before each paid phase and before each retry, before the
    provider call. `ceiling` is in US dollars.
    """
    if isinstance(ceiling, bool) or not isinstance(ceiling, (int, float)) or not math.isfinite(ceiling) or ceiling < 0:
        raise BudgetError("the cost ceiling is not a number of 0 or more. No paid call was made.")
    if estimate.currency != CEILING_CURRENCY:
        raise BudgetError(
            f"cannot compare the cost with the ceiling: the estimate is in {estimate.currency}, "
            f"and the ceiling is in {CEILING_CURRENCY}. No paid call was made."
        )
    if not math.isfinite(estimate.amount) or estimate.amount < 0:
        raise BudgetError("the cost estimate is not a number of 0 or more. No paid call was made.")
    so_far = spent(store, run_id)
    if so_far + estimate.amount > ceiling:
        raise BudgetError(
            f"the cost ceiling stops the run before the call: the cost so far is {so_far:.4f} "
            f"{CEILING_CURRENCY}, the estimate for the next call is {estimate.amount:.4f} "
            f"{CEILING_CURRENCY}, and the ceiling is {ceiling:.4f} {CEILING_CURRENCY}. "
            + price_note(estimate.price_date, estimate.price_source)
        )


def record_estimate(store: Any, run_id: str, phase: str, estimate: Estimate) -> None:
    """Store the estimate of one phase with the price date."""
    store.set_cost(
        run_id,
        phase,
        currency=estimate.currency,
        estimated=estimate.amount,
        price_date=estimate.price_date,
    )


def record_actual(
    store: Any,
    run_id: str,
    phase: str,
    results: Iterable[ModelResult],
    *,
    provider: str,
    model: str,
    mode: str,
    table: pricing.PriceTable | None = None,
) -> Actual:
    """Compute the actual cost of the results and add it to the cost of the phase.

    The cost comes from the token usage of each result, also for a result that failed:
    a provider can bill a request that did not give a good answer. The function adds
    the cost to the stored cost of the phase, so that the cost of a retry counts.
    Call it one time for each set of results. The price date is stored with the cost.
    """
    table = table if table is not None else pricing.load_table()
    base = table.price(provider, model, mode)
    amount = 0.0
    input_total = 0
    output_total = 0
    for result in results:
        price = table.price(provider, model, mode, result.input_tokens)
        amount += price.cost(result.input_tokens, result.output_tokens)
        input_total += result.input_tokens
        output_total += result.output_tokens
    earlier = 0.0
    for row in store.list_costs(run_id):
        if row["phase"] == phase and row["actual"] is not None:
            if row["currency"] != base.currency:
                raise BudgetError(
                    f"cannot add the cost of the phase {phase}: the stored cost is in "
                    f"{row['currency']}, and the price table is in {base.currency}"
                )
            earlier = row["actual"]
    total = earlier + amount
    store.set_cost(run_id, phase, currency=base.currency, actual=total, price_date=base.date)
    return Actual(
        amount=amount,
        currency=base.currency,
        input_tokens=input_total,
        output_tokens=output_total,
        price_date=base.date,
        price_source=base.source,
        phase_total=total,
    )
