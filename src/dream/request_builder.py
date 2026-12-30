"""Build the model requests of the three phases.

The functions have no argument for the mode. The batch mode and the immediate
mode call the same functions with the same input and get equal requests.

- ``extract_requests`` makes one request for each chunk of ``dream.prepare``.
- ``consolidate_requests`` makes one request for one group of candidates.
- ``critique_requests`` makes one request for one list of proposed actions.

Each piece of source text is between two delimiter lines that carry its
evidence identifier (see ``contracts.EVIDENCE_BEGIN``). The first line of a
block gives the source, the trust value, the location and the time. The
function ``neutralize`` changes the text ``<<<`` in all content, so that no
content can open or close a block.

The candidates and the actions are model output. They are data. Each one is
one line of JSON, so that it cannot contain a line that looks like a heading
or a delimiter.

A request that is larger than ``config.limits.max_input_tokens`` raises
``DreamError``. The functions never truncate.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable, Mapping, Sequence

from dream import contracts
from dream.config import Config
from dream.errors import DreamError
from dream.prepare import Chunk, PreparedRecord, estimate_tokens
from dream.providers.base import REQUEST_ID_PATTERN, ModelRequest
from dream.records import Record

# The number of hexadecimal characters of the hash in a request identifier.
REQUEST_ID_DIGITS = 24

# The start of each delimiter line. No content has this text after ``neutralize``.
DELIMITER_START = "<<<"
# The text that replaces ``<<<`` in content. The last character is U+2039.
NEUTRAL_START = "<<\u2039"

# The start of the locator of a record of the earlier decisions.
_DECISION_LOCATOR_PREFIX = "decision/"

_EVIDENCE_ID = re.compile(r"^E-[0-9a-f]{16}$")
_LINE_ENDS = re.compile(r"[\r\n\u2028\u2029]+")


def neutralize(text: str) -> str:
    """Return the text with each ``<<<`` changed, so that it cannot be a delimiter.

    The result has the same length as the text. It does not contain ``<<<``.
    """
    return text.replace(DELIMITER_START, NEUTRAL_START)


def request_id(phase: str, model: str, identifier: str) -> str:
    """Return the identifier of a request.

    The result is the phase name, ``-`` and the first 24 hexadecimal
    characters of a SHA-256 over the contract version, the model and the
    identifier of the chunk. It has only letters, digits, ``-`` and ``_``, and
    fewer than 64 characters. The same input gives the same result.
    """
    if phase not in contracts.PHASES:
        raise ValueError(f"unknown phase {phase!r}")
    text = json.dumps(
        [contracts.contract_version(), model, identifier], ensure_ascii=True, separators=(",", ":")
    )
    digest = hashlib.sha256(text.encode("ascii")).hexdigest()
    result = f"{phase}-{digest[:REQUEST_ID_DIGITS]}"
    if not REQUEST_ID_PATTERN.match(result):
        raise DreamError(f"the request identifier of the phase {phase} has a form that a provider refuses")
    return result


def _prepared(item: Record | PreparedRecord) -> PreparedRecord:
    if isinstance(item, PreparedRecord):
        return item
    if isinstance(item, Record):
        return PreparedRecord(item)
    raise TypeError("a record must be a Record or a PreparedRecord")


def _one_line(text: str) -> str:
    return neutralize(_LINE_ENDS.sub(" ", text))


def evidence_block(item: Record | PreparedRecord, *, max_chars: int | None = None) -> str:
    """Return one record between its two delimiter lines.

    The first line in the block is the header: the source, the trust value,
    the location and, if they are known, the time, the duplicates and the full
    record of a part. The content follows. The content and the header cannot
    contain a delimiter.

    Raise ``DreamError`` if the evidence identifier does not have the correct form.
    """
    prepared = _prepared(item)
    record = prepared.record
    if not isinstance(record.evidence_id, str) or not _EVIDENCE_ID.match(record.evidence_id):
        raise DreamError(
            f"a record of the source '{record.source}' has an evidence identifier that is not correct. "
            "The tool did not build the request."
        )
    location = record.locator
    if record.start or record.end:
        location = f"{location}:{record.start}-{record.end}"
    fields = [record.source, record.trust, location]
    if record.timestamp:
        fields.append(record.timestamp)
    if prepared.also_seen_in:
        fields.append("also " + " ".join(prepared.also_seen_in))
    if prepared.part_of:
        fields.append("part of " + prepared.part_of)
    header = " | ".join(_one_line(field) for field in fields)
    content = neutralize(record.content)
    if max_chars is not None and len(content) > max_chars:
        # Show both ends. Mark the omission so that absence is not treated as proof.
        half = max_chars // 2
        content = content[:half] + "\n[Source excerpt shortened]\n" + content[-half:]
    if not content.endswith("\n"):
        content += "\n"
    return (
        contracts.EVIDENCE_BEGIN.format(evidence_id=record.evidence_id)
        + "\n"
        + header
        + "\n"
        + content
        + contracts.EVIDENCE_END.format(evidence_id=record.evidence_id)
        + "\n"
    )


def _data_line(value: Any, what: str) -> str:
    """Return a value as one line of JSON that cannot contain a delimiter."""
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise DreamError(f"{what} is not JSON data: {exc}") from exc
    # ``json.dumps`` writes each control character as an escape. These two are not control characters.
    text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return neutralize(text)


def _check_model(model: str) -> None:
    if not isinstance(model, str) or not model.strip():
        raise DreamError("the model of a request is not set. Set the models in the configuration.")


def _contract_tokens(system: str, schema: Mapping[str, Any]) -> int:
    schema_text = json.dumps(schema, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return estimate_tokens(system) + estimate_tokens(schema_text)


def _build(phase: str, identifier: str, user: str, model: str, config: Config) -> ModelRequest:
    """Make the request of a phase. Raise ``DreamError`` if it is larger than the input limit."""
    system = contracts.load_prompt(phase).text
    schema = contracts.load_schema(phase)
    tokens = _contract_tokens(system, schema) + estimate_tokens(user)
    limit = config.limits.max_input_tokens
    if tokens > limit:
        raise DreamError(
            f"a request of the phase {phase} is too large: the estimate is {tokens} tokens and "
            f"limits.max_input_tokens is {limit}. The tool did not send it and did not shorten it. "
            "Increase the limit or make the input smaller."
        )
    return ModelRequest(
        request_id=request_id(phase, model, identifier),
        model=model,
        system=system,
        user=user,
        schema=schema,
        max_output_tokens=config.limits.max_output_tokens,
    )


def _text_identifier(user: str) -> str:
    """Return the identifier of a request that has no chunk: the SHA-256 of its user text."""
    return hashlib.sha256(user.encode("utf-8", "surrogatepass")).hexdigest()


def extract_requests(chunks: Iterable[Chunk], model: str, config: Config) -> list[ModelRequest]:
    """Return one extract request for each chunk, in the order of the chunks.

    Raise ``DreamError`` if a request is larger than the input limit, or if
    two chunks have the same identifier.
    """
    _check_model(model)
    requests: list[ModelRequest] = []
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.chunk_id in seen:
            raise DreamError("two chunks have the same identifier. The tool did not build the requests.")
        seen.add(chunk.chunk_id)
        parts = [
            f"Source: {_one_line(chunk.source)}\n",
            f"Pieces of evidence: {len(chunk.records)}\n",
        ]
        parts.extend("\n" + evidence_block(item) for item in chunk.records)
        requests.append(_build("extract", chunk.chunk_id, "".join(parts), model, config))
    return requests


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, str) and item]
    return []


def _own_ids(item: PreparedRecord) -> set[str]:
    ids = {item.record.evidence_id, *item.also_seen_in}
    if item.part_of:
        ids.add(item.part_of)
    return ids


def _unique(items: Iterable[Record | PreparedRecord]) -> list[PreparedRecord]:
    """Return the records as prepared records, one for each evidence identifier, in the given order."""
    result: dict[str, PreparedRecord] = {}
    for item in items:
        prepared = _prepared(item)
        result.setdefault(prepared.record.evidence_id, prepared)
    return list(result.values())


def related_records(
    candidates: Sequence[Mapping[str, Any]],
    memory_records: Iterable[Record | PreparedRecord],
    decisions: Iterable[Record | PreparedRecord],
) -> tuple[list[PreparedRecord], list[PreparedRecord]]:
    """Return the memory records and the earlier decisions that are related to the candidates.

    A candidate gives evidence identifiers (``evidence_ids``) and, if it has
    them, target paths (``target``, ``new_target``, ``targets``).

    A memory record is related when a candidate names its evidence identifier
    (or the identifier of a duplicate, or of the full record of a part), or
    when its locator is a target path. The locator of a memory record that a
    candidate names is also a target path, so that all parts of the same file
    are in the request.

    A decision is related by the same rules. It is also related when its
    content contains a target path or an evidence identifier of the candidates.

    The order of the result is the order of the input.
    """
    wanted_ids: set[str] = set()
    paths: set[str] = set()
    for candidate in candidates:
        wanted_ids.update(_strings(candidate.get("evidence_ids")))
        for key in ("target", "new_target", "targets"):
            paths.update(_strings(candidate.get(key)))

    memory = _unique(memory_records)
    named = [item for item in memory if _own_ids(item) & wanted_ids]
    paths.update(item.record.locator for item in named)
    related_memory = [item for item in memory if _own_ids(item) & wanted_ids or item.record.locator in paths]

    marks = sorted(wanted_ids | paths)
    related_decisions = []
    for item in _unique(decisions):
        record = item.record
        locator = record.locator.removeprefix(_DECISION_LOCATOR_PREFIX)
        if (
            _own_ids(item) & wanted_ids
            or record.locator in paths
            or locator in paths
            or any(mark in record.content for mark in marks)
        ):
            related_decisions.append(item)
    return related_memory, related_decisions


def _section(title: str, lines: Iterable[str], *, nested: bool = False) -> str:
    body = "".join(lines) or "(none)\n"
    heading = "###" if nested else "##"
    return f"{heading} {title}\n\n{body}"


def consolidate_requests(
    candidates: Sequence[Mapping[str, Any]],
    memory_records: Iterable[Record | PreparedRecord],
    decisions: Iterable[Record | PreparedRecord],
    model: str,
    config: Config,
    *,
    evidence: Iterable[Record | PreparedRecord] = (),
) -> list[ModelRequest]:
    """Return the consolidate request for one group of candidates.

    ``candidates`` is one group of observations of the extract phase. The
    caller makes the groups. The request has the candidates in the given
    order, and only the memory records and the earlier decisions that
    ``related_records`` gives. No candidate gives an empty list.

    Raise ``DreamError`` if the request is larger than the input limit.
    """
    _check_model(model)
    group = list(candidates)
    if not group:
        return []
    for candidate in group:
        if not isinstance(candidate, Mapping):
            raise DreamError("a candidate observation is not a JSON object. The tool did not build the request.")
    memory, earlier = related_records(group, memory_records, decisions)
    present = set().union(*(_own_ids(item) for item in (*memory, *earlier)))
    wanted = {identifier for candidate in group for identifier in _strings(candidate.get("evidence_ids"))}
    candidates_text = _section(
        "Candidate observations",
        (_data_line(dict(candidate), "a candidate observation") + "\n" for candidate in group),
    )
    memory_text = _section(
        "Related shared memory (not a repository inventory)", ("\n" + evidence_block(item) for item in memory)
    )
    decisions_text = _section("Earlier decisions", ("\n" + evidence_block(item) for item in earlier))

    def render(excerpts: list[str], shown: set[str]) -> str:
        missing = _data_line(sorted(wanted - shown), "missing citations") + "\n"
        return "\n".join((
            candidates_text,
            _section("Cited source excerpts", excerpts, nested=True),
            _section("Citations not shown", (missing,), nested=True),
            memory_text,
            decisions_text,
        ))

    overhead = _contract_tokens(contracts.load_prompt("consolidate").text, contracts.load_schema("consolidate"))
    excerpts: list[str] = []
    user = render(excerpts, present)
    for item in _unique(evidence):
        identifiers = _own_ids(item)
        if identifiers & (wanted - present):
            full = item.record.source == "documents" and item.record.locator in config.apply.allowed_paths
            for limit in ((None, 3000) if full else (3000,)):
                excerpt = "\n" + evidence_block(item, max_chars=limit)
                candidate_user = render([*excerpts, excerpt], present | identifiers)
                if overhead + estimate_tokens(candidate_user) <= config.limits.max_input_tokens:
                    excerpts.append(excerpt)
                    present.update(identifiers)
                    user = candidate_user
                    break
        if len(excerpts) >= 12:
            break
    return [_build("consolidate", _text_identifier(user), user, model, config)]


def critique_requests(
    actions: Sequence[Mapping[str, Any]],
    model: str,
    config: Config,
    *,
    evidence: Iterable[Record | PreparedRecord] = (),
) -> list[ModelRequest]:
    """Return the critique request for a list of proposed actions.

    All actions are in one request, because a finding gives the position of
    an action in the list. ``evidence`` is optional: the request has only the
    records whose evidence identifier an action names. No action gives an
    empty list.

    Raise ``DreamError`` if the request is larger than the input limit.
    """
    _check_model(model)
    items = list(actions)
    if not items:
        return []
    wanted_ids: set[str] = set()
    lines = []
    for index, action in enumerate(items):
        if not isinstance(action, Mapping):
            raise DreamError("a proposed action is not a JSON object. The tool did not build the request.")
        wanted_ids.update(_strings(action.get("evidence_ids")))
        lines.append(_data_line({"action_index": index, "action": dict(action)}, "a proposed action") + "\n")
    related = [item for item in _unique(evidence) if _own_ids(item) & wanted_ids]
    user = "\n".join(
        (
            _section("Proposed actions", lines),
            _section("Evidence", ("\n" + evidence_block(item) for item in related)),
        )
    )
    return [_build("critique", _text_identifier(user), user, model, config)]
