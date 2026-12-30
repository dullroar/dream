"""Preflight, snapshot and prepare. Stop early when nothing changed.

``start`` does all the steps before any paid work, in this order:

1. Take the repository lock.
2. Call ``policy.check``: the user must permit the clone and the provider.
3. Load the earlier state. An unfinished run of the same worktree comes back
   and no new run starts.
4. Take the snapshot of all sources.
5. Stop with ``no_new_input`` when nothing relevant changed.
6. Prepare the chunks.
7. Estimate the cost of all phases and call ``budget.check``.
8. Make the run in the state ``prepared``.

With ``dry_run``, the function does only the local steps 4, 6 and 7. It needs
no policy entry, it takes no lock and it writes nothing. It returns the
inventory.

Rules of this module:

- The function makes no model call and no network call. It never calls a
  method of the provider. It uses only the name of the provider.
- The provider is an argument. The function never chooses a provider.
- A failure that stops the work raises a ``DreamError``: ``LockedError``,
  ``NotAuthorizedError``, ``BudgetError`` or ``UsageError``.
- This module does not save a watermark. It writes the watermarks of the
  snapshot into ``snapshot.json`` of the run. ``engine.Run.save_watermarks``
  saves them when the results of the last phase are stored and parsed.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from dream import budget, contracts, engine, locks, phases, policy, pricing, records
from dream import prepare as prepare_module
from dream import snapshot as snapshot_module
from dream.config import Config
from dream.errors import BudgetError, DreamError, NotAuthorizedError, UsageError
from dream.records import Coverage, Record
from dream.repo_identity import RepoIdentity
from dream.state import StateStore

# ----- the result types. Each one is a different outcome for the user.

NO_NEW_INPUT = "no_new_input"
"""Nothing relevant changed since the last dream. The tool made zero requests."""
NO_CHANGES_PROPOSED = "no_changes_proposed"
"""The model saw the input and proposed no change. A later step returns this result."""
SOURCES_UNAVAILABLE = "sources_unavailable"
"""The tool could read no source. It cannot tell if the input changed."""
FAILED = "failed"
"""The run failed. A later step returns this result."""
STARTED = "started"
"""A run is prepared, or an unfinished run continues."""
INVENTORY = "inventory"
"""The result of a dry run: the local preflight only."""

RESULTS = (NO_NEW_INPUT, NO_CHANGES_PROPOSED, SOURCES_UNAVAILABLE, FAILED, STARTED, INVENTORY)

# ----- the modes

MODE_NOW = "now"
MODE_BATCH = "batch"
MODES = (MODE_NOW, MODE_BATCH)
_PRICE_MODES = {MODE_NOW: pricing.MODE_STANDARD, MODE_BATCH: pricing.MODE_BATCH}

TRUST_TRANSCRIPT = "transcript"

# A run in one of these states is not finished: a process must continue it.
UNFINISHED_RUN_STATES = engine.ACTIVE_RUN_STATES | {engine.VALIDATING}

# The coverage statuses of a source that the tool did read.
_READ_STATUSES = ("complete", "partial")

# The longest text that the manifest of a run accepts in one value.
_MANIFEST_TEXT = 400


@dataclass(frozen=True)
class Options:
    """The options of ``start``.

    - ``dry_run``: do the local preflight only. Send nothing and write nothing.
    - ``full_audit``: put all records in scope, also when nothing changed.
      The adapters read their sources from the start, with no watermark.
    - ``home``: the home directory that the agent adapters read. Without it
      the function uses the home directory of the user.
    - ``strict``: exclude a record that has a secret-like value.
    - ``critique``: the run has the critique phase. Its cost is in the estimate.
    - ``table``: the price table. Without it the function loads the table in use.
    - ``lock_held``: the caller holds the repository lock already.
    """

    dry_run: bool = False
    full_audit: bool = False
    home: Path | None = None
    strict: bool = False
    critique: bool = True
    table: pricing.PriceTable | None = None
    lock_held: bool = False


@dataclass(frozen=True)
class Inventory:
    """What the tool found and what it would send. It has no record content.

    ``records_found`` counts the records of all sources. ``records_in_scope``
    counts the records that the prepare step got. ``input_tokens`` is the
    estimate for the records in all chunks, without the prompts.
    ``estimate`` is ``None`` when the tool cannot establish a price.
    ``estimate_note`` then gives the reason. It also tells when the estimate
    is more than the cost ceiling.
    """

    head: str
    snapshot_hash: str
    coverage: tuple[Coverage, ...]
    records_found: int
    records_in_scope: int
    deleted: int
    changed_versions: tuple[str, ...]
    has_relevant_change: bool
    report: prepare_module.PrepareReport
    input_tokens: int
    estimate: phases.RunEstimate | None = None
    estimate_note: str = ""
    unfinished_run: str = ""

    @property
    def exclusions(self) -> tuple[prepare_module.Exclusion, ...]:
        return self.report.excluded

    @property
    def requests(self) -> int:
        """The number of requests of all phases in the estimate."""
        if self.estimate is None:
            return 0
        return sum(item.estimate.requests for item in self.estimate.phases)

    def to_dict(self) -> dict[str, Any]:
        """Return the inventory as JSON data."""
        estimate = None
        if self.estimate is not None:
            estimate = {
                "amount": self.estimate.amount,
                "currency": budget.CEILING_CURRENCY,
                "phases": [
                    {
                        "phase": item.phase,
                        "projected": item.projected,
                        "amount": item.estimate.amount,
                        "requests": item.estimate.requests,
                        "input_tokens": item.estimate.input_tokens,
                        "output_tokens": item.estimate.output_tokens,
                        "model": item.estimate.model,
                        "price_date": item.estimate.price_date,
                    }
                    for item in self.estimate.phases
                ],
            }
        return {
            "head": self.head,
            "snapshot_hash": self.snapshot_hash,
            "coverage": [item.to_dict() for item in self.coverage],
            "counts": {
                "records_found": self.records_found,
                "records_in_scope": self.records_in_scope,
                "deleted": self.deleted,
                "duplicates": self.report.duplicates,
                "redactions": self.report.redactions,
                "excluded": len(self.report.excluded),
                "records_out": self.report.records_out,
                "chunks": self.report.chunks,
            },
            "exclusions": [item.to_dict() for item in self.report.excluded],
            "changed_versions": list(self.changed_versions),
            "has_relevant_change": self.has_relevant_change,
            "input_tokens": self.input_tokens,
            "estimate": estimate,
            "estimate_note": self.estimate_note,
            "unfinished_run": self.unfinished_run,
        }

    def estimate_lines(self) -> list[str]:
        """The lines that state the estimated cost."""
        lines = list(self.estimate.report_lines()) if self.estimate is not None else []
        if self.estimate_note:
            lines.append(self.estimate_note)
        return lines

    def lines(self) -> list[str]:
        """The lines of the inventory for a report: coverage, counts and exclusions."""
        lines = ["Coverage of the sources:"]
        for item in self.coverage:
            text = f"- {item.source}: {item.status} (found {item.found}, read {item.read}, excluded {item.excluded})"
            if item.reason:
                text += f". {item.reason}"
            lines.append(text)
        lines.append(
            f"Records: {self.records_found} found, {self.records_in_scope} in scope, "
            f"{self.report.duplicates} duplicate(s), {self.report.redactions} redaction(s), "
            f"{len(self.report.excluded)} excluded, {self.deleted} deleted path(s)."
        )
        lines.append(
            f"Chunks: {self.report.chunks} with {self.report.records_out} record(s), "
            f"an estimate of {self.input_tokens} input token(s)."
        )
        if self.changed_versions:
            lines.append("Changed versions: " + ", ".join(self.changed_versions) + ".")
        for item in self.report.excluded:
            kinds = f" ({', '.join(item.kinds)})" if item.kinds else ""
            lines.append(f"Excluded: {item.source} {item.locator}: {item.reason}{kinds}")
        if self.unfinished_run:
            lines.append(f"The run {self.unfinished_run} of this worktree is not finished.")
        return lines


@dataclass(frozen=True)
class StartResult:
    """What ``start`` did.

    ``result`` is one of ``RESULTS``. ``requests`` is the number of model
    requests in the estimate: zero for ``no_new_input`` and
    ``sources_unavailable``. ``start`` itself never sends a request. ``run``
    is the run to continue when ``result`` is ``started``. ``resumed`` is true
    when that run existed before the call.
    """

    result: str
    mode: str
    provider: str
    dry_run: bool = False
    full_audit: bool = False
    requests: int = 0
    run: engine.Run | None = None
    resumed: bool = False
    inventory: Inventory | None = None
    message: str = ""
    extra_lines: tuple[str, ...] = field(default_factory=tuple)

    @property
    def run_id(self) -> str:
        return self.run.run_id if self.run is not None else ""

    @property
    def estimate(self) -> phases.RunEstimate | None:
        return self.inventory.estimate if self.inventory is not None else None

    def lines(self) -> list[str]:
        """The lines for the user. The estimated cost comes first, before all other text."""
        lines: list[str] = []
        if self.inventory is not None:
            lines.extend(self.inventory.estimate_lines())
        if self.message:
            lines.append(self.message)
        lines.extend(self.extra_lines)
        if self.inventory is not None:
            lines.extend(self.inventory.lines())
        return lines

    def to_dict(self) -> dict[str, Any]:
        """Return the result as JSON data."""
        return {
            "result": self.result,
            "mode": self.mode,
            "provider": self.provider,
            "dry_run": self.dry_run,
            "full_audit": self.full_audit,
            "requests": self.requests,
            "run_id": self.run_id,
            "resumed": self.resumed,
            "message": self.message,
            "inventory": self.inventory.to_dict() if self.inventory is not None else None,
        }


class _Preview:
    """The part of a run that ``phases.estimate_run`` reads, with no file and no database row."""

    run_id = "preview"

    def __init__(self, chunks: Sequence[prepare_module.Chunk], run_phases: Sequence[str]):
        self._chunks = [chunk.to_dict() for chunk in chunks]
        self._phases = list(run_phases)

    def phases(self) -> list[str]:
        return list(self._phases)

    def has_artifact(self, name: str) -> bool:
        return name == engine.CHUNKS

    def read_artifact(self, name: str) -> Any:
        if name != engine.CHUNKS:
            raise DreamError(f"the preview of a run has no artifact {name}")
        return self._chunks


class _NoWatermarks:
    """A view of the state store that shows no watermark.

    A full audit gives this view to ``snapshot.take``. Each adapter then reads
    its source from the start, as for a repository with no earlier dream.
    The view cannot write.
    """

    def __init__(self, store: StateStore):
        self.path = store.path

    def list_watermarks(self, clone_id: str) -> dict[str, str]:
        return {}


def _take(
    identity: RepoIdentity, config: Config, store: StateStore, home: Path, options: Options
) -> snapshot_module.Snapshot:
    source: Any = _NoWatermarks(store) if options.full_audit else store
    return snapshot_module.take(identity, config, source, home, versions)


def versions() -> dict[str, Any]:
    """Return the versions of the record schema, the prompts and the output schemas."""
    return {
        "record_schema": records.SCHEMA_VERSION,
        "prompts": "-".join(str(contracts.prompt_version(phase)) for phase in contracts.PHASES),
        "output_schemas": contracts.contract_version(),
    }


def run_phases(options: Options) -> tuple[str, ...]:
    """Return the phases of a new run."""
    return tuple(phase for phase in engine.PHASES if options.critique or phase != phases.CRITIQUE)


def find_unfinished_run(store: StateStore, identity: RepoIdentity) -> dict[str, Any] | None:
    """Return the row of the newest unfinished run of the worktree, or ``None``."""
    found = None
    for row in store.list_runs(identity.clone_id):
        if row["worktree_id"] == identity.worktree_id and row["state"] in UNFINISHED_RUN_STATES:
            found = row
    return found


def _provider_name(provider: Any) -> str:
    name = getattr(provider, "name", None)
    if not isinstance(name, str) or not name:
        raise UsageError("The provider has no name. The tool cannot check the authorization or the price.")
    return name


def _total(estimate: phases.RunEstimate, provider: str, mode: str) -> budget.Estimate:
    """Return one estimate for all phases, for the check against the cost ceiling."""
    parts = [item.estimate for item in estimate.phases]
    if len({part.currency for part in parts}) != 1:
        raise BudgetError(
            "cannot establish a price: the phases have prices in different currencies. No paid call was made."
        )
    return budget.Estimate(
        amount=estimate.amount,
        currency=parts[0].currency,
        provider=provider,
        model=" + ".join(dict.fromkeys(part.model for part in parts)),
        mode=mode,
        requests=sum(part.requests for part in parts),
        input_tokens=sum(part.input_tokens for part in parts),
        output_tokens=sum(part.output_tokens for part in parts),
        price_date=min(part.price_date for part in parts),
        price_source="; ".join(dict.fromkeys(part.price_source for part in parts)),
    )


def _short(text: str) -> str:
    return text if len(text) <= _MANIFEST_TEXT else text[: _MANIFEST_TEXT - 3] + "..."


def _coverage_for_manifest(coverage: Sequence[Coverage]) -> list[dict[str, Any]]:
    items = []
    for report in coverage:
        data = report.to_dict()
        data["reason"] = _short(str(data.get("reason", "")))
        items.append(data)
    return items


def _scope(snapshot: snapshot_module.Snapshot, config: Config, options: Options) -> tuple[Record, ...]:
    """Return the records that the prepare step gets."""
    if options.full_audit or not config.repository.incremental:
        return snapshot.records
    delta = snapshot.delta.records
    # A migration can leave the document unchanged. Revisit only the user's
    # selected documents on a Git change. Keep an empty delta free.
    if config.apply.allowed_paths and any(r.source == "git_history" for r in delta):
        seen = {r.evidence_id for r in delta}
        return delta + tuple(
            r for r in snapshot.records if r.source == "documents"
            and r.locator in config.apply.allowed_paths and r.evidence_id not in seen
        )
    return delta


def _inventory(
    snapshot: snapshot_module.Snapshot,
    scope: Sequence[Record],
    chunks: Sequence[prepare_module.Chunk],
    report: prepare_module.PrepareReport,
    estimate: phases.RunEstimate | None,
    note: str = "",
    unfinished_run: str = "",
) -> Inventory:
    return Inventory(
        head=snapshot.head,
        snapshot_hash=snapshot.snapshot_hash,
        coverage=snapshot.coverage,
        records_found=len(snapshot.records),
        records_in_scope=len(scope),
        deleted=len(snapshot.delta.deleted),
        changed_versions=snapshot.changed_versions,
        has_relevant_change=snapshot.has_relevant_change,
        report=report,
        input_tokens=sum(chunk.tokens for chunk in chunks),
        estimate=estimate,
        estimate_note=note,
        unfinished_run=unfinished_run,
    )


def _snapshot_artifact(
    snapshot: snapshot_module.Snapshot, report: prepare_module.PrepareReport, options: Options,
    estimate: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the data of ``snapshot.json``. It has no record content."""
    data = snapshot.to_dict()
    data["snapshot_hash"] = snapshot.snapshot_hash
    data["changed_versions"] = list(snapshot.changed_versions)
    data["delta"] = {"records": len(snapshot.delta.records), "deleted": list(snapshot.delta.deleted)}
    data["full_audit"] = options.full_audit
    data["prepare"] = report.to_dict()
    data["estimate"] = estimate
    return data


def _resume(row: Mapping[str, Any], store: StateStore, mode: str, provider: str, options: Options) -> StartResult:
    """Return the unfinished run. Refuse a different mode or a different provider."""
    run_id = row["run_id"]
    if row["mode"] != mode or (row["provider"] or provider) != provider:
        raise UsageError(
            f"The run {run_id} of this worktree is not finished. Its mode is '{row['mode']}' and its "
            f"provider is '{row['provider']}'. The tool does not continue a run with a different mode "
            "or a different provider. Continue that run with the same command, or cancel it."
        )
    return StartResult(
        result=STARTED,
        mode=mode,
        provider=provider,
        full_audit=options.full_audit,
        run=engine.Run.open(store, run_id),
        resumed=True,
        message=f"The run {run_id} of this worktree is not finished. The tool continues it and starts no new run.",
    )


def _dry_run(
    identity: RepoIdentity, config: Config, store: StateStore, name: str, mode: str, options: Options, home: Path
) -> StartResult:
    """The local preflight: read the sources and return the inventory. Send nothing, write nothing."""
    snapshot = _take(identity, config, store, home, options)
    scope = _scope(snapshot, config, options)
    chunks, report = prepare_module.prepare(scope, config, strict=options.strict)
    ctx = phases.PhaseContext(config, name, _PRICE_MODES[mode], options.table)
    estimate: phases.RunEstimate | None = None
    note = ""
    try:
        estimate = phases.estimate_run(_Preview(chunks, run_phases(options)), ctx)  # type: ignore[arg-type]
    except BudgetError as error:
        note = f"The tool cannot estimate the cost: {error}"
    else:
        ceiling = config.budget.max_cost_usd
        if estimate.amount > ceiling:
            note = (
                f"The estimate is more than the cost ceiling of {ceiling:.4f} {budget.CEILING_CURRENCY}. "
                "A real run stops before the first paid call."
            )
    unfinished = find_unfinished_run(store, identity)
    inventory = _inventory(
        snapshot, scope, chunks, report, estimate, note, unfinished["run_id"] if unfinished else ""
    )
    if not snapshot.has_relevant_change and not options.full_audit:
        message = "Dry run. Nothing relevant changed since the last dream. A real run makes zero requests."
    else:
        message = "Dry run. The tool sent nothing and changed nothing."
    return StartResult(
        result=INVENTORY,
        mode=mode,
        provider=name,
        dry_run=True,
        full_audit=options.full_audit,
        requests=inventory.requests,
        inventory=inventory,
        message=message,
    )


def _start(
    identity: RepoIdentity, config: Config, store: StateStore, name: str, mode: str, options: Options, home: Path
) -> StartResult:
    # No data of the repository is read before the user permits the clone and the provider.
    policy.check(identity, name)

    unfinished = find_unfinished_run(store, identity)
    if unfinished is not None:
        return _resume(unfinished, store, mode, name, options)

    snapshot = _take(identity, config, store, home, options)
    empty_report = prepare_module.prepare((), config, strict=options.strict)[1]

    if not snapshot.records and not any(item.status in _READ_STATUSES for item in snapshot.coverage):
        return StartResult(
            result=SOURCES_UNAVAILABLE,
            mode=mode,
            provider=name,
            full_audit=options.full_audit,
            inventory=_inventory(snapshot, (), (), empty_report, None),
            message="The tool could read no source. It made zero requests. See the coverage of the sources.",
        )

    if not options.full_audit and config.budget.skip_unchanged and not snapshot.has_relevant_change:
        return StartResult(
            result=NO_NEW_INPUT,
            mode=mode,
            provider=name,
            inventory=_inventory(snapshot, (), (), empty_report, None),
            message="Nothing relevant changed since the last dream. The tool made zero requests.",
        )

    scope = _scope(snapshot, config, options)
    if any(record.trust == TRUST_TRANSCRIPT for record in scope):
        try:
            policy.check(identity, name, (policy.SOURCE_TRANSCRIPTS,))
        except NotAuthorizedError as error:
            raise NotAuthorizedError(
                f"{error} As an alternative, set repository.include_session_history to false in the configuration."
            ) from error

    chunks, report = prepare_module.prepare(scope, config, strict=options.strict)
    if not chunks:
        return StartResult(
            result=NO_NEW_INPUT,
            mode=mode,
            provider=name,
            full_audit=options.full_audit,
            inventory=_inventory(snapshot, scope, chunks, report, None),
            message="The sources have no record to send. The tool made zero requests.",
        )

    # The estimate of all phases and the check of the ceiling come before the run exists.
    # Thus a run that is too expensive leaves no file and no row.
    phase_list = run_phases(options)
    ctx = phases.PhaseContext(config, name, _PRICE_MODES[mode], options.table)
    estimate = phases.estimate_run(_Preview(chunks, phase_list), ctx)  # type: ignore[arg-type]
    run_id = engine.new_run_id()
    budget.check(store, run_id, _total(estimate, name, ctx.mode), config.budget.max_cost_usd)

    inventory = _inventory(snapshot, scope, chunks, report, estimate)
    run = engine.Run.create(
        store,
        clone_id=identity.clone_id,
        mode=mode,
        provider=name,
        head=identity.head,
        snapshot_hash=snapshot.snapshot_hash,
        worktree_id=identity.worktree_id,
        repo_root=str(identity.root),
        models={"extraction": config.models.extraction, "consolidation": config.models.consolidation},
        contract_version=contracts.contract_version(),
        coverage=_coverage_for_manifest(snapshot.coverage),
        phases=phase_list,
        snapshot=_snapshot_artifact(snapshot, report, options, inventory.to_dict()["estimate"]),
        chunks=[chunk.to_dict() for chunk in chunks],
        run_id=run_id,
    )
    extra = ()
    if options.full_audit:
        extra = ("This is a full audit: all records are in scope, not only the changes since the last dream.",)
    return StartResult(
        result=STARTED,
        mode=mode,
        provider=name,
        full_audit=options.full_audit,
        requests=inventory.requests,
        run=run,
        inventory=inventory,
        message=f"The run {run.run_id} is prepared. No request was sent yet.",
        extra_lines=extra,
    )


def start(
    identity: RepoIdentity,
    config: Config,
    store: StateStore,
    provider: Any,
    mode: str,
    options: Options | None = None,
) -> StartResult:
    """Do all the steps before any paid work and return what to do next.

    ``provider`` is the provider that the caller selected. This function uses
    its name for the authorization and for the prices. It calls no method of
    the provider. ``mode`` is ``now`` or ``batch``.

    Raise ``LockedError`` when another process works on the repository,
    ``NotAuthorizedError`` when the user did not permit the submission, and
    ``BudgetError`` when the estimate of all phases is more than the ceiling
    or when a model has no price. In each of these cases nothing was sent and
    no run was made.
    """
    options = options if options is not None else Options()
    if mode not in MODES:
        raise UsageError(f"'{mode}' is not a mode. The modes are: {', '.join(MODES)}.")
    name = _provider_name(provider)
    home = Path(options.home) if options.home is not None else Path.home()

    if options.dry_run:
        return _dry_run(identity, config, store, name, mode, options, home)

    lock = nullcontext() if options.lock_held else locks.repo_lock(identity.clone_id)
    with lock:
        return _start(identity, config, store, name, mode, options, home)
