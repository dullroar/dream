"""Deduplicate, redact and chunk the records before a model request.

``prepare(records, config)`` does this work, in this order:

1. Exclude a record whose locator is a restricted file name.
2. Drop exact duplicates by ``content_hash``. Keep the record with the
   strongest trust. Keep the evidence identifiers of the dropped records.
3. Apply ``redact.classify`` to each record that stays.
4. Sort the records by source, locator and start. Group them by source.
5. Split each group into chunks that agree with the token budget.

The function makes no model call and no network call. It does not read or
write a file. The same input gives the same chunks and the same chunk
identifiers.

Notes on the result:

- A record in a chunk has the clean (redacted) text. Its ``evidence_id`` and
  its ``content_hash`` are those of the source record, so that a later step
  can compare them with the repository.
- A record that is larger than one chunk becomes parts. Each part is a new
  record with its own ``start``, ``end`` and ``evidence_id``. ``part_of`` has
  the evidence identifier of the full record. The line numbers of a part are
  counted in the clean text.
- The report has counts, kinds, locators and reasons. It has no secret value
  and no fingerprint.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Any, Iterable

from dream import redact
from dream.config import Config
from dream.errors import UsageError
from dream.records import Record, trust_rank

# The number of characters that the estimate counts as one token.
CHARS_PER_TOKEN = 3

# The tokens that stay free in each request for the instructions and the
# output schema. A caller that knows the real size gives ``prompt_allowance``.
PROMPT_ALLOWANCE_TOKENS = 4000

# The tokens for the delimiters and the field names around one record.
RECORD_OVERHEAD_TOKENS = 24

REASON_RESTRICTED = "restricted-file"
REASON_SECRET = "secret-found"


def estimate_tokens(text: str) -> int:
    """Return an estimate of the number of tokens in the text.

    The estimate is the number of characters divided by 3, rounded up. It is
    conservative for English text and for code. All token estimates of this
    module come from this function, so that a later step can replace it.
    """
    return -(-len(text) // CHARS_PER_TOKEN)


@dataclass(frozen=True)
class PreparedRecord:
    """One record in a chunk, with clean text.

    ``also_seen_in`` has the evidence identifiers of the duplicates that
    ``prepare`` dropped. ``part_of`` is the evidence identifier of the full
    record when this record is one part of a split record. If not, it is empty.
    """

    record: Record
    also_seen_in: tuple[str, ...] = ()
    part_of: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return the prepared record as JSON data."""
        return {
            "record": self.record.to_dict(),
            "also_seen_in": list(self.also_seen_in),
            "part_of": self.part_of,
        }


@dataclass(frozen=True)
class Chunk:
    """A group of records of one source for one model request.

    ``chunk_id`` is the SHA-256 of the evidence identifiers of the records.
    ``tokens`` is the estimate for all records, with their overhead.
    """

    chunk_id: str
    source: str
    records: tuple[PreparedRecord, ...]
    tokens: int

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        """Return the evidence identifiers of the records, in chunk order."""
        return tuple(item.record.evidence_id for item in self.records)

    def to_dict(self) -> dict[str, Any]:
        """Return the chunk as JSON data."""
        return {
            "chunk_id": self.chunk_id,
            "source": self.source,
            "tokens": self.tokens,
            "records": [item.to_dict() for item in self.records],
        }


@dataclass(frozen=True)
class Exclusion:
    """One record that ``prepare`` did not put in a chunk. It has no secret value."""

    evidence_id: str
    source: str
    locator: str
    reason: str
    kinds: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the exclusion as JSON data."""
        return {
            "evidence_id": self.evidence_id,
            "source": self.source,
            "locator": self.locator,
            "reason": self.reason,
            "kinds": list(self.kinds),
        }


@dataclass(frozen=True)
class PrepareReport:
    """What ``prepare`` did. It has no secret value.

    - ``records_in``: the number of records that the caller gave.
    - ``duplicates``: the number of records dropped as exact duplicates.
    - ``redactions``: the number of secret-like values replaced in the text.
    - ``redaction_kinds``: (kind, count) pairs, sorted by kind.
    - ``excluded``: the records left out, each with its reason.
    - ``split_records``: the number of records split into parts.
    - ``records_out``: the number of records and parts in all chunks.
    - ``chunks``: the number of chunks.
    - ``chunk_budget_tokens``: the token limit of one chunk.
    - ``filter_secrets``: false when the configuration turns the filter off.
    - ``strict``: true when a record with a finding is excluded.
    """

    records_in: int
    duplicates: int
    redactions: int
    redaction_kinds: tuple[tuple[str, int], ...]
    excluded: tuple[Exclusion, ...]
    split_records: int
    records_out: int
    chunks: int
    chunk_budget_tokens: int
    filter_secrets: bool
    strict: bool

    def to_dict(self) -> dict[str, Any]:
        """Return the report as JSON data."""
        return {
            "records_in": self.records_in,
            "duplicates": self.duplicates,
            "redactions": self.redactions,
            "redaction_kinds": dict(self.redaction_kinds),
            "excluded": [item.to_dict() for item in self.excluded],
            "split_records": self.split_records,
            "records_out": self.records_out,
            "chunks": self.chunks,
            "chunk_budget_tokens": self.chunk_budget_tokens,
            "filter_secrets": self.filter_secrets,
            "strict": self.strict,
        }


def chunk_id(evidence_ids: Iterable[str]) -> str:
    """Return the identifier of a chunk: the SHA-256 of its evidence identifiers.

    The function encodes the identifiers as a JSON list, in chunk order.
    """
    text = json.dumps(list(evidence_ids), ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def record_overhead_tokens(record: Record) -> int:
    """Return the estimate for the fields of a record other than the content."""
    header = "".join((record.evidence_id, record.source, record.trust, record.locator, record.timestamp))
    return estimate_tokens(header) + RECORD_OVERHEAD_TOKENS


def record_tokens(item: PreparedRecord) -> int:
    """Return the estimate for one prepared record in a request."""
    seen = "".join(item.also_seen_in) + item.part_of
    return estimate_tokens(item.record.content) + record_overhead_tokens(item.record) + estimate_tokens(seen)


def _order(record: Record) -> tuple[Any, ...]:
    return (record.source, record.locator, record.start, record.end, record.evidence_id)


def _deduplicate(records: list[Record]) -> tuple[list[tuple[Record, tuple[str, ...]]], int]:
    """Keep one record for each content hash. Return the kept records and the number dropped."""
    groups: dict[str, list[Record]] = {}
    for record in records:
        groups.setdefault(record.content_hash, []).append(record)
    kept: list[tuple[Record, tuple[str, ...]]] = []
    dropped = 0
    for group in groups.values():
        group.sort(key=lambda record: (trust_rank(record.trust),) + _order(record))
        others = sorted({record.evidence_id for record in group[1:]} - {group[0].evidence_id})
        kept.append((group[0], tuple(others)))
        dropped += len(group) - 1
    return kept, dropped


def _units(text: str, max_chars: int) -> list[tuple[int, str]]:
    """Return the text as (line number, text) units. No unit is longer than ``max_chars``.

    A unit is one line with its line end. A line that is too long becomes
    two or more units with the same line number.
    """
    units: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(keepends=True), start=1):
        for position in range(0, len(line), max_chars):
            units.append((number, line[position : position + max_chars]))
    return units


def _split(item: PreparedRecord, budget: int) -> list[PreparedRecord]:
    """Split one record that is too large into parts at line boundaries."""
    record = item.record
    whole_id = record.evidence_id
    # All parts have a header of the same size, because an evidence identifier has a fixed length.
    fixed = record_overhead_tokens(record) + estimate_tokens("".join(item.also_seen_in) + whole_id)
    max_chars = (budget - fixed) * CHARS_PER_TOKEN
    if max_chars < 1:
        raise UsageError(
            "limits.max_input_tokens is too small for one record of source "
            f"'{record.source}'. Increase the value."
        )
    line_count = len(record.content.splitlines())
    # Use the line numbers of the source when the record has them. If not, count from 1.
    has_lines = record.start >= 1 and record.end - record.start + 1 == line_count
    offset = record.start - 1 if has_lines else 0

    groups: list[list[tuple[int, str]]] = []
    size = 0
    for unit in _units(record.content, max_chars):
        if not groups or size + len(unit[1]) > max_chars:
            groups.append([])
            size = 0
        groups[-1].append(unit)
        size += len(unit[1])

    parts: list[PreparedRecord] = []
    seen: set[str] = set()
    for group in groups:
        part = Record.create(
            source=record.source,
            trust=record.trust,
            clone_id=record.clone_id,
            locator=record.locator,
            content="".join(text for _, text in group),
            start=group[0][0] + offset,
            end=group[-1][0] + offset,
            timestamp=record.timestamp,
        )
        # Two pieces of one line with the same text have the same identifier. One is sufficient.
        if part.evidence_id in seen:
            continue
        seen.add(part.evidence_id)
        parts.append(PreparedRecord(part, item.also_seen_in, whole_id))
    return parts


def _chunks_of_source(source: str, items: list[PreparedRecord], budget: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    current: list[PreparedRecord] = []
    tokens = 0

    def close() -> None:
        nonlocal current, tokens
        if current:
            ids = [item.record.evidence_id for item in current]
            chunks.append(Chunk(chunk_id(ids), source, tuple(current), tokens))
        current, tokens = [], 0

    for item in items:
        cost = record_tokens(item)
        if tokens + cost > budget:
            close()
        current.append(item)
        tokens += cost
    close()
    return chunks


def prepare(
    records: Iterable[Record],
    config: Config,
    *,
    strict: bool = False,
    prompt_allowance: int = PROMPT_ALLOWANCE_TOKENS,
) -> tuple[list[Chunk], PrepareReport]:
    """Deduplicate, redact and chunk the records. Return ``(chunks, report)``.

    A chunk holds whole records of one source, up to
    ``config.limits.max_input_tokens`` minus ``prompt_allowance``. In strict
    mode, a record with a secret-like value is excluded completely. If
    ``config.safety.filter_secrets`` is false, the function does not look for
    secret-like values, but it still excludes a restricted file.

    Raise ``UsageError`` when the token limit leaves no space for the records.
    """
    budget = config.limits.max_input_tokens - prompt_allowance
    if prompt_allowance < 0 or budget < 1:
        raise UsageError(
            f"limits.max_input_tokens ({config.limits.max_input_tokens}) must be larger than the "
            f"allowance for the prompt ({prompt_allowance} tokens)."
        )
    filter_secrets = config.safety.filter_secrets
    all_records = list(records)
    excluded: list[Exclusion] = []

    allowed: list[Record] = []
    for record in all_records:
        if redact.is_restricted_path(record.locator):
            excluded.append(Exclusion(record.evidence_id, record.source, record.locator, REASON_RESTRICTED))
        else:
            allowed.append(record)

    kept, duplicates = _deduplicate(allowed)

    kinds: dict[str, int] = {}
    clean: list[PreparedRecord] = []
    for record, also_seen_in in kept:
        if filter_secrets:
            result = redact.classify(record.content, strict)
            found = sorted({finding.kind for finding in result.findings})
            if result.excluded:
                excluded.append(
                    Exclusion(record.evidence_id, record.source, record.locator, REASON_SECRET, tuple(found))
                )
                continue
            for finding in result.findings:
                kinds[finding.kind] = kinds.get(finding.kind, 0) + 1
            if result.findings:
                record = replace(record, content=result.text)
        clean.append(PreparedRecord(record, also_seen_in))

    clean.sort(key=lambda item: _order(item.record))
    by_source: dict[str, list[PreparedRecord]] = {}
    split_records = 0
    for item in clean:
        group = by_source.setdefault(item.record.source, [])
        if record_tokens(item) > budget:
            split_records += 1
            group.extend(_split(item, budget))
        else:
            group.append(item)

    chunks: list[Chunk] = []
    for source, items in by_source.items():
        chunks.extend(_chunks_of_source(source, items, budget))

    excluded.sort(key=lambda item: (item.source, item.locator, item.evidence_id, item.reason))
    report = PrepareReport(
        records_in=len(all_records),
        duplicates=duplicates,
        redactions=sum(kinds.values()),
        redaction_kinds=tuple(sorted(kinds.items())),
        excluded=tuple(excluded),
        split_records=split_records,
        records_out=sum(len(chunk.records) for chunk in chunks),
        chunks=len(chunks),
        chunk_budget_tokens=budget,
        filter_secrets=filter_secrets,
        strict=strict,
    )
    return chunks, report
