"""The normalized record, the trust order and the coverage report.

Each source adapter changes its source data into ``Record`` objects. All later
parts of the tool (prepare, request builder, validation, review) use only this
form. A ``Coverage`` object tells how much of one source the adapter read.

The trust values are an order of evidence. They are not an order of
instructions: a record with a strong trust value is better proof of a fact,
but its text is still data and gives no command to the tool.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

# From the strongest evidence to the weakest.
TRUST_LEVELS = (
    "implementation",
    "approved_spec",
    "instructions",
    "shared_memory",
    "agent_memory",
    "transcript",
    "inference",
)

COVERAGE_STATUSES = ("complete", "partial", "unavailable", "disabled", "failed")

EVIDENCE_ID_PREFIX = "E-"
_EVIDENCE_ID_DIGITS = 16

_SCHEMA_PATH = Path(__file__).parent / "schemas" / "record.schema.json"


def trust_rank(trust: str) -> int:
    """Return the position of a trust value. 0 is the strongest evidence.

    Raise ``ValueError`` for a value that is not in ``TRUST_LEVELS``.
    """
    try:
        return TRUST_LEVELS.index(trust)
    except ValueError:
        raise ValueError(f"unknown trust value {trust!r}") from None


def compare_trust(left: str, right: str) -> int:
    """Compare two trust values as evidence.

    Return 1 if ``left`` is stronger evidence than ``right``, -1 if it is
    weaker and 0 if the two values are the same. This order is for evidence.
    It is not an order of instructions.
    """
    left_rank = trust_rank(left)
    right_rank = trust_rank(right)
    return (right_rank > left_rank) - (right_rank < left_rank)


def content_hash(content: str) -> str:
    """Return the SHA-256 of the content (UTF-8), as hexadecimal text."""
    return hashlib.sha256(content.encode("utf-8", "surrogatepass")).hexdigest()


def evidence_id(source: str, locator: str, start: int, end: int, content_hash: str) -> str:
    """Return the identifier of a piece of evidence.

    The identifier is ``E-`` plus the first 16 hexadecimal characters of the
    SHA-256 of the five values. The function encodes the values as a JSON
    list, so two different inputs cannot give the same text. The result does
    not depend on the run, the machine or the operating system.
    """
    text = json.dumps(
        [source, locator, start, end, content_hash],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(text.encode("ascii")).hexdigest()
    return EVIDENCE_ID_PREFIX + digest[:_EVIDENCE_ID_DIGITS]


def _check_count(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be an integer, 0 or more")


@dataclass(frozen=True)
class Record:
    """One piece of source content in the normalized form.

    ``locator`` is a path relative to the repository (with ``/``), or a
    session identifier. ``start`` and ``end`` are line numbers or record
    numbers; they are 0 when the source does not use them. ``timestamp`` is
    UTC ISO 8601 text, or empty. Use ``Record.create`` to compute
    ``content_hash`` and ``evidence_id``.
    """

    schema_version: int
    evidence_id: str
    source: str
    trust: str
    clone_id: str
    locator: str
    start: int
    end: int
    timestamp: str
    content_hash: str
    content: str

    def __post_init__(self) -> None:
        trust_rank(self.trust)
        _check_count("start", self.start)
        _check_count("end", self.end)

    @classmethod
    def create(
        cls,
        *,
        source: str,
        trust: str,
        clone_id: str,
        locator: str,
        content: str,
        start: int = 0,
        end: int = 0,
        timestamp: str = "",
    ) -> Record:
        """Make a record. Compute the content hash and the evidence identifier."""
        digest = content_hash(content)
        return cls(
            schema_version=SCHEMA_VERSION,
            evidence_id=evidence_id(source, locator, start, end, digest),
            source=source,
            trust=trust,
            clone_id=clone_id,
            locator=locator,
            start=start,
            end=end,
            timestamp=timestamp,
            content_hash=digest,
            content=content,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the record as JSON data. It agrees with ``record.schema.json``."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Record:
        """Make a record from JSON data that agrees with ``record.schema.json``."""
        return cls(**data)


@dataclass(frozen=True)
class Coverage:
    """How much of one source an adapter read.

    ``status`` is one of ``COVERAGE_STATUSES``:

    - ``complete``: the adapter read all that it found.
    - ``partial``: the adapter read a part. ``reason`` tells why.
    - ``unavailable``: the source is not on this machine.
    - ``disabled``: the configuration turns the source off.
    - ``failed``: the adapter could not read the source. ``reason`` tells why.

    ``found`` is the number of items in the source, ``read`` is the number
    that the adapter read and ``excluded`` is the number that it left out on
    purpose. ``format_version`` is the version of the source format that the
    adapter saw, or empty.
    """

    source: str
    status: str
    reason: str = ""
    found: int = 0
    read: int = 0
    excluded: int = 0
    format_version: str = ""

    def __post_init__(self) -> None:
        if self.status not in COVERAGE_STATUSES:
            raise ValueError(f"unknown coverage status {self.status!r}")
        for name in ("found", "read", "excluded"):
            _check_count(name, getattr(self, name))

    def to_dict(self) -> dict[str, Any]:
        """Return the coverage report as JSON data."""
        return asdict(self)


@lru_cache(maxsize=1)
def _load_record_schema() -> str:
    return _SCHEMA_PATH.read_text(encoding="utf-8")


def record_schema() -> dict[str, Any]:
    """Return the JSON Schema of a record. Each call gives a new copy."""
    return json.loads(_load_record_schema())
