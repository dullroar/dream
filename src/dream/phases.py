"""The logic of the three model phases: extract, consolidate and critique.

This module has no knowledge of the transport. The immediate mode and the
batch mode call the same functions:

1. ``plan_extract``, ``plan_consolidate`` or ``plan_critique`` builds the
   requests of a phase, checks the cost ceiling and stores the requests.
2. The transport sends the requests (``pending_requests``, ``mark_sent``).
3. ``accept_results`` matches the results by ``request_id``, parses each one
   with ``contracts.parse_output``, stores them and records the actual cost.
4. ``phase_complete`` says if all requests have a final state.
5. ``retry_set`` gives the requests that can be sent again, after a check of
   the cost ceiling.

Rules of this module:

- All state is in the run: the database and the artifacts. A new process can
  continue at any point.
- A result whose text does not agree with the schema is a failed request.
  The module does not repair it and does not guess. It is not retryable.
- ``budget.check`` runs with the estimate of the whole phase before the
  requests of the phase are stored, and again for each retry set.
- The critique phase runs only when the run has it in its list of phases.
  The caller makes that list from the configuration. ``estimate_run`` gives
  the first estimate. It includes the critique phase when the run has it.
- The model output is data. It never chooses a model, a path or a command.
"""
from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from dream import budget, contracts, engine, pricing, routing
from dream import request_builder as rb
from dream.config import Config
from dream.errors import BudgetError, DreamError
from dream.prepare import Chunk, PreparedRecord, estimate_tokens, record_tokens
from dream.providers.base import (
    RESULT_CANCELLED,
    RESULT_EXPIRED,
    RESULT_FAILED,
    RESULT_SUCCEEDED,
    ModelRequest,
    ModelResult,
)
from dream.records import Record, content_hash
from dream.state import DuplicateError

EXTRACT, CONSOLIDATE, CRITIQUE = engine.PHASES

# The names of the sources that give the shared memory and the earlier decisions.
MEMORY_SOURCE = "repository_memory"
DECISIONS_SOURCE = "earlier_dreams"

# The error text of a result that does not agree with the schema.
INVALID_OUTPUT = "the output of the model does not agree with the schema of the phase"

# The largest number of schema errors that the results file keeps for one request.
MAX_STORED_ERRORS = 20

_REQUEST_FIELDS = tuple(field.name for field in dataclasses.fields(ModelRequest))
_OPEN_REQUEST_STATES = (engine.REQUEST_PENDING, engine.REQUEST_SUBMITTED)
_RETRY_REQUEST_STATES = (engine.REQUEST_FAILED, engine.REQUEST_EXPIRED)
_RESULT_TO_REQUEST_STATE = {
    RESULT_SUCCEEDED: engine.REQUEST_SUCCEEDED,
    RESULT_FAILED: engine.REQUEST_FAILED,
    RESULT_EXPIRED: engine.REQUEST_EXPIRED,
    RESULT_CANCELLED: engine.REQUEST_CANCELLED,
}


@dataclass(frozen=True)
class PhaseContext:
    """What the phase functions must know apart from the run.

    ``provider`` is the name of the provider in the price table. ``mode`` is
    ``pricing.MODE_STANDARD`` or ``pricing.MODE_BATCH``. It selects the price
    only. It does not change a request. ``table`` is optional: without it the
    functions load the price table in use.
    """

    config: Config
    provider: str
    mode: str
    table: pricing.PriceTable | None = None

    def price_table(self) -> pricing.PriceTable:
        return self.table if self.table is not None else pricing.load_table()


@dataclass(frozen=True)
class Accepted:
    """What one call of ``accept_results`` did.

    The first five fields have request identifiers. ``ignored`` has the
    results of requests that had a final state already. ``unknown`` has the
    results that agree with no request of the phase. ``cost`` is the actual
    cost of the accepted results.
    """

    succeeded: tuple[str, ...]
    failed: tuple[str, ...]
    retryable: tuple[str, ...]
    ignored: tuple[str, ...]
    unknown: tuple[str, ...]
    cost: float
    complete: bool


@dataclass(frozen=True)
class PhaseEstimate:
    """The estimate of one phase. ``projected`` is true when the requests do not exist yet."""

    phase: str
    estimate: budget.Estimate
    projected: bool


@dataclass(frozen=True)
class RunEstimate:
    """The estimate of all phases of a run. This is the first estimate that the user sees."""

    phases: tuple[PhaseEstimate, ...]

    @property
    def amount(self) -> float:
        return sum(item.estimate.amount for item in self.phases)

    def phase(self, name: str) -> PhaseEstimate | None:
        for item in self.phases:
            if item.phase == name:
                return item
        return None

    def report_lines(self) -> list[str]:
        """The lines for a report: one line for each phase, then the total."""
        lines = []
        for item in self.phases:
            kind = "projected" if item.projected else "from the requests"
            lines.append(f"Phase {item.phase} ({kind}). " + item.estimate.report_line())
        lines.append(f"Estimated cost of all phases: {self.amount:.4f} {budget.CEILING_CURRENCY}.")
        return lines


# ----- artifacts: chunks, requests, results


def _prepared_from(data: Any) -> PreparedRecord:
    return PreparedRecord(
        Record.from_dict(dict(data["record"])),
        tuple(data.get("also_seen_in") or ()),
        data.get("part_of") or "",
    )


def load_chunks(run: engine.Run) -> list[Chunk]:
    """Return the chunks of the run from ``chunks.json``.

    The file has a list of ``Chunk.to_dict()`` values, or an object with that
    list in the key ``chunks``. A file with another form raises ``DreamError``.
    """
    data = run.read_artifact(engine.CHUNKS)
    items = data.get("chunks") if isinstance(data, dict) else data
    try:
        if not isinstance(items, list):
            raise TypeError("the file has no list of chunks")
        return [
            Chunk(
                item["chunk_id"],
                item["source"],
                tuple(_prepared_from(record) for record in item["records"]),
                item["tokens"],
            )
            for item in items
        ]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise DreamError(f"the artifact {engine.CHUNKS} of the run {run.run_id} is not valid: {exc}") from exc


def _records_of(chunks: Iterable[Chunk]) -> list[PreparedRecord]:
    return [item for chunk in chunks for item in chunk.records]


def _own_ids(item: PreparedRecord) -> set[str]:
    ids = {item.record.evidence_id, *item.also_seen_in}
    if item.part_of:
        ids.add(item.part_of)
    return ids


def _plan(run: engine.Run, phase: str) -> dict[str, Any]:
    data = run.read_artifact(engine.requests_name(phase))
    if not isinstance(data, dict) or not isinstance(data.get("requests"), list):
        raise DreamError(f"the requests of the phase {phase} of the run {run.run_id} are not valid")
    return data


def load_requests(run: engine.Run, phase: str) -> list[ModelRequest]:
    """Return the stored requests of a phase, in the order of the plan."""
    try:
        return [
            ModelRequest(**{name: item[name] for name in _REQUEST_FIELDS})
            for item in _plan(run, phase)["requests"]
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise DreamError(
            f"the requests of the phase {phase} of the run {run.run_id} are not valid: {exc}"
        ) from exc


def request_meta(run: engine.Run, phase: str) -> dict[str, dict[str, Any]]:
    """Return the notes of the plan for each request: request identifier -> notes."""
    return {item["request_id"]: dict(item.get("meta") or {}) for item in _plan(run, phase)["requests"]}


def max_attempts(run: engine.Run, phase: str) -> int:
    """The number of times that one request of the phase can be sent: 1 plus the retries."""
    value = _plan(run, phase).get("max_attempts")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise DreamError(f"the requests of the phase {phase} of the run {run.run_id} have no retry limit")
    return value


def stored_results(run: engine.Run, phase: str) -> dict[str, dict[str, Any]]:
    """Return the stored results of a phase: request identifier -> result. No file gives an empty dict."""
    name = engine.results_name(phase)
    if not run.has_artifact(name):
        return {}
    data = run.read_artifact(name)
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, dict):
        raise DreamError(f"the results of the phase {phase} of the run {run.run_id} are not valid")
    return results


def parsed_outputs(run: engine.Run, phase: str) -> list[tuple[str, Any]]:
    """Return (request identifier, parsed output) for each request that succeeded, in plan order."""
    results = stored_results(run, phase)
    outputs = []
    for request in load_requests(run, phase):
        entry = results.get(request.request_id)
        if entry and entry.get("status") == RESULT_SUCCEEDED and entry.get("parsed") is not None:
            outputs.append((request.request_id, entry["parsed"]))
    return outputs


def candidates_of(run: engine.Run) -> list[dict[str, Any]]:
    """Return the candidate observations of the extract phase, in plan order."""
    return [
        dict(observation)
        for _, output in parsed_outputs(run, EXTRACT)
        for observation in output["observations"]
    ]


def proposed_actions(run: engine.Run) -> list[dict[str, Any]]:
    """Return the proposed actions of the consolidate phase as one list, in plan order.

    In the output of one request, ``depends_on`` has positions in the list of
    that request. This function changes them to positions in the full list.
    """
    actions: list[dict[str, Any]] = []
    for _, output in parsed_outputs(run, CONSOLIDATE):
        base = len(actions)
        for action in output["actions"]:
            item = dict(action)
            item["depends_on"] = [base + index for index in action["depends_on"]]
            actions.append(item)
    return actions


def document_inputs(run: engine.Run) -> dict[int, dict[str, Record]]:
    """Map each action index to whole, unredacted documents in its own request."""
    if not run.has_artifact(engine.CHUNKS) or not run.has_artifact(engine.requests_name(CONSOLIDATE)):
        return {}
    docs = {
        item.record.evidence_id: item for item in _records_of(load_chunks(run))
        if item.record.source == "documents" and not item.part_of
        and content_hash(item.record.content) == item.record.content_hash
        and rb.neutralize(item.record.content) == item.record.content
    }
    requests = {req.request_id: req.user for req in load_requests(run, CONSOLIDATE)}
    result = {}
    for request_id, output in parsed_outputs(run, CONSOLIDATE):
        user = requests[request_id]
        visible = set(re.findall(r"^<<<EVIDENCE (E-[0-9a-f]{16})>>>$", user, re.MULTILINE))
        for action in output["actions"]:
            shown = {}
            cited = visible.intersection(action["evidence_ids"])
            # A document cannot corroborate its own factual correction.
            if action["operation"] == "synchronize" and len(cited) < 2:
                cited.clear()
            for identifier in cited:
                item = docs.get(identifier)
                if item and rb.evidence_block(item) in user:
                    shown[item.record.locator] = item.record
            result[len(result)] = shown
    return result


# ----- estimates and the cost ceiling


def _combine(parts: Sequence[budget.Estimate]) -> budget.Estimate:
    """Return one estimate for the estimates of two or more models."""
    if len(parts) == 1:
        return parts[0]
    currencies = {part.currency for part in parts}
    if len(currencies) != 1:
        raise BudgetError(
            "cannot establish a price: the models of the phase have prices in different currencies. "
            "No paid call was made."
        )
    first = parts[0]
    return budget.Estimate(
        amount=sum(part.amount for part in parts),
        currency=first.currency,
        provider=first.provider,
        model=" + ".join(part.model for part in parts),
        mode=first.mode,
        requests=sum(part.requests for part in parts),
        input_tokens=sum(part.input_tokens for part in parts),
        output_tokens=sum(part.output_tokens for part in parts),
        # The oldest date is the conservative statement about the age of the prices.
        price_date=min(part.price_date for part in parts),
        price_source="; ".join(dict.fromkeys(part.price_source for part in parts)),
    )


def estimate_requests(requests: Sequence[ModelRequest], ctx: PhaseContext) -> budget.Estimate:
    """Return the conservative estimate of a set of requests. The requests can have different models.

    A model that is not in the price table raises ``BudgetError``, also when there is no request.
    """
    table = ctx.price_table()
    by_model: dict[str, list[ModelRequest]] = {}
    for request in requests:
        by_model.setdefault(request.model, []).append(request)
    if not by_model:
        by_model[ctx.config.models.extraction] = []
    return _combine(
        [budget.estimate(items, ctx.provider, model, ctx.mode, table) for model, items in sorted(by_model.items())]
    )


def _base_tokens(phase: str) -> int:
    """The tokens of the prompt and the schema of a phase."""
    schema = json.dumps(contracts.load_schema(phase), ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return estimate_tokens(contracts.load_prompt(phase).text) + estimate_tokens(schema)


def _projection(
    count: int, input_tokens: int, models: Sequence[str], ctx: PhaseContext
) -> budget.Estimate:
    """Return the estimate of ``count`` requests that do not exist yet.

    Each request has ``input_tokens`` input tokens and the full output limit.
    The function uses the model of ``models`` that gives the highest cost.
    """
    table = ctx.price_table()
    output_tokens = ctx.config.limits.max_output_tokens
    best: tuple[float, str, pricing.Price] | None = None
    for model in models:
        base = table.price(ctx.provider, model, ctx.mode)
        cost = table.price(ctx.provider, model, ctx.mode, input_tokens).cost(input_tokens, output_tokens)
        if best is None or cost > best[0]:
            best = (cost, model, base)
    if best is None:
        raise BudgetError("cannot establish a price: the configuration has no model. No paid call was made.")
    cost, model, base = best
    return budget.Estimate(
        amount=cost * count,
        currency=base.currency,
        provider=ctx.provider,
        model=model,
        mode=ctx.mode,
        requests=count,
        input_tokens=input_tokens * count,
        output_tokens=output_tokens * count,
        price_date=base.date,
        price_source=base.source,
    )


def estimate_run(run: engine.Run, ctx: PhaseContext) -> RunEstimate:
    """Return the estimate of all phases of the run, with the critique phase if the run has it.

    A phase that has stored requests gets the estimate of those requests. The
    extract phase with no stored requests gets the estimate of the requests
    that ``plan_extract`` will build. A later phase with no stored requests
    gets a projection, because its input is the output of the phase before it:

    - consolidate: one request for each extract request. The input is the
      prompt, the full output of one extract request, and all the shared
      memory and earlier decisions in the chunks.
    - critique: one request. The input is the prompt and the full output of
      all consolidate requests.

    A projection never has more input than ``limits.max_input_tokens`` for
    one request, and it uses the model with the highest cost. The real
    numbers can be higher: ``budget.check`` runs again before each phase.
    This function stores nothing and makes no paid call.
    """
    config = ctx.config
    limit = config.limits.max_input_tokens
    output = config.limits.max_output_tokens
    chunks: list[Chunk] | None = None
    items: list[PhaseEstimate] = []
    count = 0
    for phase in run.phases():
        if run.has_artifact(engine.requests_name(phase)):
            requests = load_requests(run, phase)
            items.append(PhaseEstimate(phase, estimate_requests(requests, ctx), False))
            count = len(requests)
            continue
        if chunks is None:
            chunks = load_chunks(run)
        if phase == EXTRACT:
            requests = rb.extract_requests(chunks, routing.model_for_phase(EXTRACT, config), config)
            items.append(PhaseEstimate(phase, estimate_requests(requests, ctx), False))
            count = len(requests)
        elif phase == CONSOLIDATE:
            context = sum(
                record_tokens(item)
                for item in _records_of(chunks)
                if item.record.source in (MEMORY_SOURCE, DECISIONS_SOURCE)
                or (item.record.source == "documents" and item.record.locator in config.apply.allowed_paths)
            )
            tokens = min(limit, _base_tokens(phase) + output + context)
            items.append(PhaseEstimate(phase, _projection(count, tokens, routing.models_of(config), ctx), True))
        else:
            tokens = min(limit, _base_tokens(phase) + count * output)
            model = routing.model_for_phase(CRITIQUE, config)
            items.append(PhaseEstimate(phase, _projection(1 if count else 0, tokens, [model], ctx), True))
            count = 1 if count else 0
    return RunEstimate(tuple(items))


def _check_budget(run: engine.Run, requests: Sequence[ModelRequest], ctx: PhaseContext) -> budget.Estimate:
    estimate = estimate_requests(requests, ctx)
    budget.check(run.store, run.run_id, estimate, ctx.config.budget.max_cost_usd)
    return estimate


def check_budget(run: engine.Run, phase: str, ctx: PhaseContext) -> budget.Estimate:
    """Check the cost ceiling for the stored requests of a phase that have no result yet.

    A transport can call this function immediately before it sends a phase,
    for example in a new process. It raises ``BudgetError`` when the cost so
    far plus the estimate is more than the ceiling.
    """
    states = _request_rows(run, phase)
    requests = [
        request
        for request in load_requests(run, phase)
        if states[request.request_id]["state"] in _OPEN_REQUEST_STATES
    ]
    return _check_budget(run, requests, ctx)


# ----- plan a phase


def _request_rows(run: engine.Run, phase: str) -> dict[str, dict[str, Any]]:
    return {row["request_id"]: row for row in run.store.list_requests(run.run_id, phase)}


def _store_plan(
    run: engine.Run,
    phase: str,
    requests: Sequence[ModelRequest],
    metas: Sequence[Mapping[str, Any]],
    ctx: PhaseContext,
) -> list[ModelRequest]:
    """Check the cost ceiling, then store the requests of a phase. Return the requests."""
    state = run.phase_state(phase)
    if state not in (None, engine.PHASE_PENDING, engine.PHASE_FAILED, engine.PHASE_EXPIRED):
        raise DreamError(
            f"the requests of the phase {phase} of the run {run.run_id} cannot change: "
            f"the phase is in the state {state!r}"
        )
    ids = [request.request_id for request in requests]
    if len(set(ids)) != len(ids):
        raise DreamError(f"two requests of the phase {phase} have the same identifier. The tool stored no request.")
    # The check is before the first write: a phase that is too expensive leaves no request.
    estimate = _check_budget(run, requests, ctx)
    data = {
        "phase": phase,
        "contract_version": contracts.contract_version(),
        "prompt_version": contracts.prompt_version(phase),
        "max_attempts": 1 + ctx.config.limits.max_retries,
        "estimate": dataclasses.asdict(estimate),
        "requests": [
            {**dataclasses.asdict(request), "meta": dict(meta)} for request, meta in zip(requests, metas)
        ],
    }
    if state == engine.PHASE_PENDING:
        # A process stopped after it added the phase. Write the requests again.
        run.check_upstream(phase)
        run.write_artifact(engine.requests_name(phase), data)
        for request_id in ids:
            try:
                run.store.add_request(run.run_id, phase, request_id, state=engine.REQUEST_PENDING)
            except DuplicateError:
                pass
    else:
        run.start_phase(phase, data, ids)
    budget.record_estimate(run.store, run.run_id, phase, estimate)
    if not requests:
        # A phase with no request has no paid call. Its empty result is complete.
        run.set_phase_state(phase, engine.PHASE_RUNNING)
        run.store_results(phase, {"phase": phase, "results": {}})
        run.mark_parsed(phase)
    return list(requests)


def plan_extract(run: engine.Run, ctx: PhaseContext) -> list[ModelRequest]:
    """Build and store the extract requests: one request for each chunk of the run.

    Raise ``BudgetError``, and store nothing, when the estimate of the phase
    is more than the cost ceiling permits.
    """
    chunks = load_chunks(run)
    requests = rb.extract_requests(chunks, routing.model_for_phase(EXTRACT, ctx.config), ctx.config)
    metas = [{"chunk_id": chunk.chunk_id, "source": chunk.source} for chunk in chunks]
    return _store_plan(run, EXTRACT, requests, metas, ctx)


def _canonical(candidate: Mapping[str, Any]) -> str:
    return json.dumps(candidate, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str)


def group_candidates(
    candidates: Iterable[Mapping[str, Any]],
    records: Iterable[PreparedRecord] = (),
    memory_records: Iterable[PreparedRecord] = (),
    *,
    known_evidence_ids: Iterable[str] | None = None,
) -> list[routing.CandidateGroup]:
    """Put the candidates in groups by target path and by shared evidence.

    Two candidates are in the same group when they name the same piece of
    evidence, or when their evidence is in the same file of the shared
    memory (the target path). The relation is transitive. A candidate with no
    such link can also match on a specific quoted name across sources.

    ``records`` gives the duplicates: an identifier in ``also_seen_in`` is the
    same evidence as the record that has it. ``memory_records`` gives the
    target paths.

    The result is deterministic. Equal candidates count one time. The
    candidates of a group, and the groups, are in sorted order. The order of
    the input has no effect.
    """
    alias: dict[str, str] = {}
    for item in records:
        for other in item.also_seen_in:
            alias.setdefault(other, item.record.evidence_id)
    paths: dict[str, str] = {}
    for item in memory_records:
        for identifier in sorted(_own_ids(item)):
            paths.setdefault(alias.get(identifier, identifier), item.record.locator)

    unique = {_canonical(candidate): candidate for candidate in candidates}
    order = sorted(unique)
    parent: dict[Any, Any] = {}

    def find(node: Any) -> Any:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(left: Any, right: Any) -> None:
        left, right = find(left), find(right)
        if left != right:
            # The smaller node is the root, so that the result does not depend on the order.
            low, high = sorted((left, right), key=repr)
            parent[high] = low

    evidence: dict[str, list[str]] = {}
    targets: dict[str, set[str]] = {}
    for key in order:
        ids = sorted({alias.get(item, item) for item in routing.evidence_ids_of(unique[key])})
        evidence[key] = ids
        targets[key] = {paths[item] for item in ids if item in paths}
        find(("c", key))
        for item in ids:
            union(("c", key), ("e", item))
        for path in targets[key]:
            union(("c", key), ("p", path))

    # Two sessions rarely share an evidence ID. Compare observations about
    # the same concrete name. A match is a retrieval hint, never a citation.
    # One key per observation and a small fan-out keep common terms local.
    topics: dict[str, list[str]] = {}
    for key in order:
        match = re.search(r"`([A-Za-z0-9_./-]{4,128})`", str(unique[key].get("statement", "")))
        if match and match[1] not in {"AGENTS.md", "README.md", "memory", "memory/"}:
            topics.setdefault(match[1], []).append(key)
    for related in topics.values():
        if 2 <= len(related) <= 8:
            for key in related[1:]:
                union(("c", related[0]), ("c", key))

    members: dict[Any, list[str]] = {}
    for key in order:
        members.setdefault(find(("c", key)), []).append(key)

    known = frozenset(known_evidence_ids) if known_evidence_ids is not None else None
    groups = []
    for keys in members.values():
        group_targets = sorted(set().union(*(targets[key] for key in keys)))
        group_evidence = sorted({item for key in keys for item in evidence[key]})
        groups.append((group_targets, group_evidence, keys))
    groups.sort()
    return [
        routing.CandidateGroup(tuple(unique[key] for key in keys), known, tuple(group_targets))
        for group_targets, _, keys in groups
    ]


def plan_consolidate(
    run: engine.Run,
    ctx: PhaseContext,
    *,
    memory_records: Iterable[Record | PreparedRecord] | None = None,
    decisions: Iterable[Record | PreparedRecord] | None = None,
) -> list[ModelRequest]:
    """Build and store the consolidate requests: one request for each group of candidates.

    The candidates are the stored output of the extract phase. Without
    ``memory_records`` and ``decisions``, the function takes the records of
    the sources ``repository_memory`` and ``earlier_dreams`` from the chunks.
    ``routing.model_for_group`` gives the model of each group.

    Raise ``DreamError`` when the results of the extract phase are not stored
    and parsed. Raise ``BudgetError``, and store nothing, when the estimate of
    the phase is more than the cost ceiling permits.
    """
    run.check_upstream(CONSOLIDATE)
    config = ctx.config
    records = _records_of(load_chunks(run))
    memory = _as_prepared(memory_records, records, MEMORY_SOURCE)
    earlier = _as_prepared(decisions, records, DECISIONS_SOURCE)
    known: set[str] = set()
    for item in (*records, *memory, *earlier):
        known |= _own_ids(item)
    groups = group_candidates(
        candidates_of(run), (*records, *memory, *earlier), memory, known_evidence_ids=known
    )
    requests: list[ModelRequest] = []
    metas: list[dict[str, Any]] = []
    for group in groups:
        model = routing.model_for_group(group, config)
        built = rb.consolidate_requests(group.candidates, memory, earlier, model, config, evidence=records)
        reasons = routing.escalation_reasons(group, config)
        for request in built:
            requests.append(request)
            metas.append(
                {
                    "candidates": len(group.candidates),
                    "targets": list(group.targets),
                    "escalation_reasons": list(reasons),
                    "stronger_model": routing.needs_stronger_model(group, config),
                }
            )
    return _store_plan(run, CONSOLIDATE, requests, metas, ctx)


def _as_prepared(
    given: Iterable[Record | PreparedRecord] | None, records: Sequence[PreparedRecord], source: str
) -> list[PreparedRecord]:
    if given is None:
        return [item for item in records if item.record.source == source]
    return [item if isinstance(item, PreparedRecord) else PreparedRecord(item) for item in given]


def critique_enabled(run: engine.Run) -> bool:
    """Return true when the run has the critique phase."""
    return CRITIQUE in run.phases()


def plan_critique(
    run: engine.Run,
    ctx: PhaseContext,
    *,
    evidence: Iterable[Record | PreparedRecord] | None = None,
) -> list[ModelRequest]:
    """Build and store the critique request for the proposed actions of the run.

    The phase is optional. When the run does not have the critique phase, the
    function builds nothing, stores nothing and returns an empty list.
    Without ``evidence``, the function takes the records of the chunks.

    Raise ``DreamError`` when the results of the consolidate phase are not
    stored and parsed. Raise ``BudgetError``, and store nothing, when the
    estimate of the phase is more than the cost ceiling permits.
    """
    if not critique_enabled(run):
        return []
    run.check_upstream(CRITIQUE)
    config = ctx.config
    records = list(evidence) if evidence is not None else _records_of(load_chunks(run))
    actions = proposed_actions(run)
    requests = rb.critique_requests(actions, routing.model_for_phase(CRITIQUE, config), config, evidence=records)
    metas = [{"actions": len(actions)} for _ in requests]
    return _store_plan(run, CRITIQUE, requests, metas, ctx)


# ----- send, accept, retry


def pending_requests(run: engine.Run, phase: str) -> list[ModelRequest]:
    """Return the stored requests of a phase that are in the state ``pending``, in plan order."""
    rows = _request_rows(run, phase)
    return [
        request
        for request in load_requests(run, phase)
        if rows[request.request_id]["state"] == engine.REQUEST_PENDING
    ]


def mark_sent(run: engine.Run, phase: str, request_ids: Iterable[str]) -> None:
    """Record that the transport sends the requests now. Each call counts one attempt.

    A request in the state ``failed`` or ``expired`` goes to ``pending`` and
    then to ``submitted``. Call ``retry_set`` first: this function does not
    check the retry limit or the cost ceiling.
    """
    rows = _request_rows(run, phase)
    for request_id in request_ids:
        row = rows.get(request_id)
        if row is None:
            raise DreamError(f"the phase {phase} of the run {run.run_id} has no request {request_id}")
        if row["state"] in _RETRY_REQUEST_STATES:
            run.set_request_state(request_id, engine.REQUEST_PENDING)
        run.set_request_state(request_id, engine.REQUEST_SUBMITTED, attempts=row["attempts"] + 1)


def _entry(phase: str, result: ModelResult) -> dict[str, Any]:
    """Return the stored form of one result. An output that is not valid becomes a failed result."""
    status = result.status
    error = result.error
    retryable = bool(result.retryable) and status == RESULT_FAILED
    parsed = None
    errors: list[str] = []
    if status == RESULT_SUCCEEDED:
        parsed, errors = contracts.parse_output(phase, result.text)
        if errors:
            # No repair and no guess: the request failed, and the same request gives no better answer.
            status, parsed, error, retryable = RESULT_FAILED, None, INVALID_OUTPUT, False
    elif status == RESULT_EXPIRED:
        # The provider did not process the request. The same request can succeed later.
        retryable = True
    return {
        "status": status,
        "provider_status": result.status,
        "text": result.text,
        "parsed": parsed,
        "schema_errors": errors[:MAX_STORED_ERRORS],
        "error": error,
        "retryable": retryable,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
    }


def accept_results(
    run: engine.Run, phase: str, results: Iterable[ModelResult], ctx: PhaseContext
) -> Accepted:
    """Match the results to the requests of a phase, parse them, store them and record the cost.

    - The match is by ``request_id``, never by position.
    - A result of a request that has a final state already is ignored, so
      that a result that arrives two times is not billed two times in the record.
    - A result that agrees with no request of the phase is not stored.
    - A result whose text does not agree with the schema is a failed request.
    - The results file is written before the database changes.
    - The actual cost comes from the token usage, also for a failed result.

    When all requests have a final state, the phase goes to ``parsed``. If no
    request gave a valid result, the phase goes to ``failed``. The function
    can be called many times for one phase: a batch can give its results in
    parts, and a retry gives new results.
    """
    state = run.phase_state(phase)
    if state is None:
        raise DreamError(f"the phase {phase} of the run {run.run_id} did not start")
    requests = {request.request_id: request for request in load_requests(run, phase)}
    rows = _request_rows(run, phase)
    entries: dict[str, dict[str, Any]] = {}
    ignored: list[str] = []
    unknown: list[str] = []
    for result in results:
        request_id = result.request_id
        if request_id not in requests or request_id not in rows:
            unknown.append(request_id)
        elif rows[request_id]["state"] not in _OPEN_REQUEST_STATES or request_id in entries:
            ignored.append(request_id)
        else:
            entries[request_id] = _entry(phase, result)

    cost = 0.0
    if entries:
        if state == engine.PHASE_PENDING:
            run.set_phase_state(phase, engine.PHASE_RUNNING)
        stored = dict(stored_results(run, phase))
        stored.update(entries)
        ordered = {request_id: stored[request_id] for request_id in requests if request_id in stored}
        run.store_results(phase, {"phase": phase, "results": ordered})

        table = ctx.price_table()
        currency = budget.CEILING_CURRENCY
        price_date = None
        for request_id, entry in entries.items():
            row = rows[request_id]
            price = table.price(ctx.provider, requests[request_id].model, ctx.mode, entry["input_tokens"])
            amount = price.cost(entry["input_tokens"], entry["output_tokens"])
            currency, price_date = price.currency, price.date
            cost += amount
            if row["state"] == engine.REQUEST_PENDING:
                run.set_request_state(request_id, engine.REQUEST_SUBMITTED, attempts=row["attempts"] + 1)
            # The tokens and the cost of all attempts of the request are added.
            run.set_request_state(
                request_id,
                _RESULT_TO_REQUEST_STATE[entry["status"]],
                input_tokens=(row["input_tokens"] or 0) + entry["input_tokens"],
                output_tokens=(row["output_tokens"] or 0) + entry["output_tokens"],
                cost=(row["cost"] or 0.0) + amount,
                error=entry["error"] or None,
            )
        # The cost of the phase is the sum over its requests. A second call gives the same sum.
        total = sum(row["cost"] or 0.0 for row in run.store.list_requests(run.run_id, phase))
        run.store.set_cost(run.run_id, phase, currency=currency, actual=total, price_date=price_date)

    complete = _finish(run, phase)
    return Accepted(
        succeeded=tuple(key for key, entry in entries.items() if entry["status"] == RESULT_SUCCEEDED),
        failed=tuple(key for key, entry in entries.items() if entry["status"] != RESULT_SUCCEEDED),
        retryable=tuple(key for key, entry in entries.items() if entry["retryable"]),
        ignored=tuple(ignored),
        unknown=tuple(unknown),
        cost=cost,
        complete=complete,
    )


def _can_retry(row: Mapping[str, Any], results: Mapping[str, Mapping[str, Any]], limit: int) -> bool:
    """True when the request failed with ``retryable`` true and has an attempt left."""
    if row["state"] not in _RETRY_REQUEST_STATES:
        return False
    entry = results.get(row["request_id"])
    return bool(entry and entry.get("retryable")) and row["attempts"] < limit


def phase_complete(run: engine.Run, phase: str) -> bool:
    """Return true when all requests of the phase have a final state.

    A final state is: ``succeeded``, ``cancelled``, or ``failed`` or
    ``expired`` with no retry that is permitted. A phase that did not start
    is not complete. A phase with no request is complete.
    """
    if run.phase_state(phase) is None:
        return False
    limit = max_attempts(run, phase)
    results = stored_results(run, phase)
    for row in run.store.list_requests(run.run_id, phase):
        if row["state"] in _OPEN_REQUEST_STATES or _can_retry(row, results, limit):
            return False
    return True


def _finish(run: engine.Run, phase: str) -> bool:
    """When the phase is complete, move it from ``results_stored`` to ``parsed`` or ``failed``."""
    if not phase_complete(run, phase):
        return False
    if run.phase_state(phase) == engine.PHASE_RESULTS_STORED:
        rows = run.store.list_requests(run.run_id, phase)
        if not rows or any(row["state"] == engine.REQUEST_SUCCEEDED for row in rows):
            run.mark_parsed(phase)
        else:
            run.set_phase_state(
                phase, engine.PHASE_FAILED, error="no request of the phase gave a valid result"
            )
    return True


def retry_set(run: engine.Run, phase: str, ctx: PhaseContext) -> list[ModelRequest]:
    """Return the requests of the phase that the transport can send again, in plan order.

    The set has only the requests that failed with ``retryable`` true and
    that have attempts left (``limits.max_retries`` at the time of the plan).
    The function calls ``budget.check`` with the estimate of the set. It
    raises ``BudgetError`` when the retry is more than the cost ceiling
    permits. It changes no state: call ``mark_sent`` when the requests go out.
    """
    if run.phase_state(phase) is None:
        return []
    limit = max_attempts(run, phase)
    results = stored_results(run, phase)
    rows = _request_rows(run, phase)
    requests = [
        request
        for request in load_requests(run, phase)
        if _can_retry(rows[request.request_id], results, limit)
    ]
    if requests:
        _check_budget(run, requests, ctx)
    return requests
