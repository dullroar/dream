"""Read the decisions of earlier dreams for the repository.

The source is the ``decisions`` table of the state store. The adapter reads
only the rows of the ``clone_id`` of the repository. It never returns a
decision of a different clone.

One recommendation (one action fingerprint) gives one record. The record has
the newest decision (for example accepted, rejected, superseded or pending)
and the decisions before it. The trust is ``inference``: a recommendation came
from a model, and a decision about it is not proof of a fact.

The watermark is the identifier of the newest decision row. The adapter
returns all recommendations in each dream, because a rejected recommendation
must not come back without new evidence.

The adapter only reads. It does not make a state database that does not exist.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from dream import userdirs
from dream.adapters.base import SourceAdapter, SourceContext
from dream.errors import DreamError
from dream.records import Coverage, Record
from dream.state import DB_NAME, SCHEMA_VERSION, StateStore

#: The start of the locator of each record. The fingerprint follows it.
LOCATOR_PREFIX = "decision/"


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _content(rows: list[dict[str, Any]]) -> str:
    """The content of the record of one fingerprint. ``rows`` are oldest first and not empty."""
    newest = rows[-1]
    data = {
        "fingerprint": _text(newest.get("fingerprint")),
        "decision": _text(newest.get("decision")),
        "time": _text(newest.get("time")),
        "evidence_hash": _text(newest.get("evidence_hash")),
        "run_id": _text(newest.get("run_id")),
        "earlier_decisions": [
            {"decision": _text(row.get("decision")), "time": _text(row.get("time"))}
            for row in rows[:-1]
        ],
    }
    return json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


class EarlierDreamsAdapter(SourceAdapter):
    """Read the decisions about the recommendations of earlier dreams."""

    name = "earlier_dreams"

    def __init__(self, state_directory: Path | None = None) -> None:
        #: A directory that replaces ``userdirs.state_dir()``, or ``None``.
        self.state_directory = state_directory

    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        clone_id = context.repo.clone_id
        if not clone_id:
            reason = "the repository has no clone identifier"
            return [], Coverage(source=self.name, status="failed", reason=reason), context.watermark
        try:
            directory = Path(self.state_directory) if self.state_directory else userdirs.state_dir()
            if not (directory / DB_NAME).is_file():
                # No dream wrote a decision on this machine.
                return [], Coverage(source=self.name, status="complete"), context.watermark
            with StateStore(directory) as store:
                rows = store.list_decisions(clone_id)
        except (DreamError, sqlite3.Error, OSError) as exc:
            reason = f"cannot read the decisions of earlier dreams: {exc}"
            return [], Coverage(source=self.name, status="failed", reason=reason), context.watermark

        # A second check, so that a change of the query cannot leak a different clone.
        rows = [row for row in rows if row.get("clone_id") == clone_id]
        by_fingerprint: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_fingerprint.setdefault(_text(row.get("fingerprint")), []).append(row)

        records = [
            Record.create(
                source=self.name,
                trust="inference",
                clone_id=clone_id,
                locator=LOCATOR_PREFIX + fingerprint,
                timestamp=_text(history[-1].get("time")),
                content=_content(history),
            )
            for fingerprint, history in by_fingerprint.items()
        ]
        coverage = Coverage(
            source=self.name,
            status="complete",
            found=len(records),
            read=len(records),
            format_version=str(SCHEMA_VERSION),
        )
        watermark = str(rows[-1]["id"]) if rows else context.watermark
        return records, coverage, watermark


ADAPTER = EarlierDreamsAdapter()
