"""SQLite state store: runs, phases, requests, watermarks, decisions and costs.

The database is `state.db` in `userdirs.state_dir()`. It is outside every repository.
The store never holds a credential and never holds raw source content.
Run artifacts are files in `state_dir()/runs/<run id>/`.

Each write method uses one transaction and commits before it returns.
Other modules read and write the database only through `StateStore`.
"""
from __future__ import annotations

import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from dream import userdirs
from dream.errors import DreamError

SCHEMA_VERSION = 1
DB_NAME = "state.db"

_KEEP: Any = object()
"""Default of an update argument. It means: do not change the column."""

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta ("
    " key TEXT PRIMARY KEY,"
    " value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS runs ("
    " run_id TEXT PRIMARY KEY,"
    " clone_id TEXT NOT NULL,"
    " worktree_id TEXT,"
    " repo_root TEXT,"
    " mode TEXT NOT NULL,"
    " provider TEXT,"
    " head TEXT,"
    " snapshot_hash TEXT,"
    " state TEXT NOT NULL,"
    " created_at TEXT NOT NULL,"
    " updated_at TEXT NOT NULL,"
    " finished_at TEXT)",
    "CREATE INDEX IF NOT EXISTS runs_clone ON runs (clone_id, created_at)",
    "CREATE TABLE IF NOT EXISTS phases ("
    " run_id TEXT NOT NULL REFERENCES runs (run_id),"
    " phase TEXT NOT NULL,"
    " state TEXT NOT NULL,"
    " batch_id TEXT,"
    " started_at TEXT NOT NULL,"
    " updated_at TEXT NOT NULL,"
    " finished_at TEXT,"
    " error TEXT,"
    " PRIMARY KEY (run_id, phase))",
    "CREATE TABLE IF NOT EXISTS requests ("
    " run_id TEXT NOT NULL REFERENCES runs (run_id),"
    " phase TEXT NOT NULL,"
    " request_id TEXT NOT NULL,"
    " state TEXT NOT NULL,"
    " attempts INTEGER NOT NULL DEFAULT 0,"
    " input_tokens INTEGER,"
    " output_tokens INTEGER,"
    " cost REAL,"
    " error TEXT,"
    " created_at TEXT NOT NULL,"
    " updated_at TEXT NOT NULL,"
    " PRIMARY KEY (run_id, request_id))",
    "CREATE TABLE IF NOT EXISTS watermarks ("
    " clone_id TEXT NOT NULL,"
    " source TEXT NOT NULL,"
    " value TEXT NOT NULL,"
    " run_id TEXT,"
    " updated_at TEXT NOT NULL,"
    " PRIMARY KEY (clone_id, source))",
    "CREATE TABLE IF NOT EXISTS decisions ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " clone_id TEXT NOT NULL,"
    " fingerprint TEXT NOT NULL,"
    " decision TEXT NOT NULL,"
    " evidence_hash TEXT,"
    " run_id TEXT,"
    " time TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS decisions_key ON decisions (clone_id, fingerprint, id)",
    "CREATE TABLE IF NOT EXISTS costs ("
    " run_id TEXT NOT NULL REFERENCES runs (run_id),"
    " phase TEXT NOT NULL,"
    " estimated REAL,"
    " actual REAL,"
    " currency TEXT NOT NULL,"
    " price_date TEXT,"
    " PRIMARY KEY (run_id, phase))",
)


class DuplicateError(DreamError):
    """A row with the same key is already in the database."""


def utc_now() -> str:
    """The current time in UTC, as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def new_run_id() -> str:
    """A new random run id."""
    return uuid.uuid4().hex


class StateStore:
    """The state database of the tool. Use it as a context manager, or call `close()`."""

    def __init__(self, directory: Path | None = None):
        directory = userdirs.ensure_private(Path(directory) if directory else userdirs.state_dir())
        self.path = directory / DB_NAME
        if not self.path.exists():
            # Create the file with a private mode before SQLite opens it.
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
            except OSError as exc:
                raise DreamError(f"cannot create the state database {self.path}: {exc}") from exc
        try:
            self._conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        except sqlite3.Error as exc:
            raise DreamError(f"cannot open the state database {self.path}: {exc}") from exc
        self._conn.row_factory = sqlite3.Row
        try:
            self._check_version()
            if os.name == "posix":
                os.chmod(self.path, 0o600)
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._init_schema()
        except sqlite3.Error as exc:
            self._conn.close()
            raise DreamError(f"cannot use the state database {self.path}: {exc}") from exc
        except BaseException:
            self._conn.close()
            raise

    # ----- life cycle

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> StateStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _stored_version(self) -> int | None:
        """The schema version in the file, or None for a new file. This method does not write."""
        found = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
        ).fetchone()
        if found is None:
            return None
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        if row is None:
            return None
        try:
            return int(row["value"])
        except (TypeError, ValueError):
            raise DreamError(
                f"the state database {self.path} has a schema version that is not a number"
            ) from None

    def _check_version(self) -> None:
        version = self._stored_version()
        if version is not None and version > SCHEMA_VERSION:
            raise DreamError(
                f"the state database {self.path} has schema version {version}. "
                f"This version of dream knows schema version {SCHEMA_VERSION}. "
                "Install a newer version of dream. The file was not changed."
            )

    def _init_schema(self) -> None:
        with self._tx() as conn:
            # Check again inside the write transaction: another process can have changed the file.
            self._check_version()
            for statement in _SCHEMA:
                conn.execute(statement)
            conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """One write transaction. It commits on success and rolls back on an error."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except sqlite3.IntegrityError as exc:
            self._conn.execute("ROLLBACK")
            name = getattr(exc, "sqlite_errorname", "") or ""
            if "FOREIGNKEY" in name:
                raise DreamError(f"the state database has no such run: {exc}") from exc
            raise DuplicateError(f"the state database has this row already: {exc}") from exc
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")

    def _one(self, sql: str, args: tuple) -> dict[str, Any] | None:
        row = self._conn.execute(sql, args).fetchone()
        return dict(row) if row is not None else None

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        return [dict(row) for row in self._conn.execute(sql, args).fetchall()]

    def _update(self, table: str, values: dict[str, Any], where: dict[str, Any]) -> None:
        """Set the columns in `values` (without the `_KEEP` entries) on exactly one row."""
        values = {name: value for name, value in values.items() if value is not _KEEP}
        sets = ", ".join(f"{name} = ?" for name in values)
        cond = " AND ".join(f"{name} = ?" for name in where)
        with self._tx() as conn:
            cur = conn.execute(
                f"UPDATE {table} SET {sets} WHERE {cond}", (*values.values(), *where.values())
            )
            if cur.rowcount != 1:
                raise DreamError(f"the state database has no such row in {table}: {where}")

    # ----- meta

    def schema_version(self) -> int:
        version = self._stored_version()
        if version is None:
            raise DreamError(f"the state database {self.path} has no schema version")
        return version

    # ----- runs

    def create_run(
        self,
        *,
        clone_id: str,
        mode: str,
        worktree_id: str | None = None,
        repo_root: str | None = None,
        provider: str | None = None,
        head: str | None = None,
        snapshot_hash: str | None = None,
        state: str = "created",
        run_id: str | None = None,
    ) -> str:
        """Add a run and return its id."""
        run_id = run_id or new_run_id()
        now = utc_now()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO runs (run_id, clone_id, worktree_id, repo_root, mode, provider, head,"
                " snapshot_hash, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, clone_id, worktree_id, repo_root, mode, provider, head,
                 snapshot_hash, state, now, now),
            )
        return run_id

    def set_run_state(
        self,
        run_id: str,
        state: str,
        *,
        finished: bool = False,
        snapshot_hash: Any = _KEEP,
        head: Any = _KEEP,
        provider: Any = _KEEP,
    ) -> None:
        """Set the state of a run. `finished=True` records the end time also."""
        now = utc_now()
        values = {
            "state": state,
            "updated_at": now,
            "finished_at": now if finished else _KEEP,
            "snapshot_hash": snapshot_hash,
            "head": head,
            "provider": provider,
        }
        self._update("runs", values, {"run_id": run_id})

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM runs WHERE run_id = ?", (run_id,))

    def list_runs(self, clone_id: str | None = None) -> list[dict[str, Any]]:
        """The runs, oldest first. With `clone_id`, only the runs of that clone."""
        if clone_id is None:
            return self._all("SELECT * FROM runs ORDER BY created_at, rowid")
        return self._all(
            "SELECT * FROM runs WHERE clone_id = ? ORDER BY created_at, rowid", (clone_id,)
        )

    # ----- phases

    def add_phase(
        self, run_id: str, phase: str, *, state: str = "pending", batch_id: str | None = None
    ) -> None:
        now = utc_now()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO phases (run_id, phase, state, batch_id, started_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, phase, state, batch_id, now, now),
            )

    def update_phase(
        self,
        run_id: str,
        phase: str,
        *,
        state: Any = _KEEP,
        batch_id: Any = _KEEP,
        error: Any = _KEEP,
        finished: bool = False,
    ) -> None:
        now = utc_now()
        values = {
            "state": state,
            "batch_id": batch_id,
            "error": error,
            "updated_at": now,
            "finished_at": now if finished else _KEEP,
        }
        self._update("phases", values, {"run_id": run_id, "phase": phase})

    def get_phase(self, run_id: str, phase: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM phases WHERE run_id = ? AND phase = ?", (run_id, phase))

    def list_phases(self, run_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM phases WHERE run_id = ? ORDER BY rowid", (run_id,))

    # ----- requests

    def add_request(
        self, run_id: str, phase: str, request_id: str, *, state: str = "pending"
    ) -> None:
        """Add a request. A second request with the same (run id, request id) raises DuplicateError."""
        now = utc_now()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO requests (run_id, phase, request_id, state, attempts, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
                (run_id, phase, request_id, state, now, now),
            )

    def update_request(
        self,
        run_id: str,
        request_id: str,
        *,
        state: Any = _KEEP,
        attempts: Any = _KEEP,
        input_tokens: Any = _KEEP,
        output_tokens: Any = _KEEP,
        cost: Any = _KEEP,
        error: Any = _KEEP,
    ) -> None:
        values = {
            "state": state,
            "attempts": attempts,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost": cost,
            "error": error,
            "updated_at": utc_now(),
        }
        self._update("requests", values, {"run_id": run_id, "request_id": request_id})

    def get_request(self, run_id: str, request_id: str) -> dict[str, Any] | None:
        return self._one(
            "SELECT * FROM requests WHERE run_id = ? AND request_id = ?", (run_id, request_id)
        )

    def list_requests(self, run_id: str, phase: str | None = None) -> list[dict[str, Any]]:
        if phase is None:
            return self._all("SELECT * FROM requests WHERE run_id = ? ORDER BY rowid", (run_id,))
        return self._all(
            "SELECT * FROM requests WHERE run_id = ? AND phase = ? ORDER BY rowid", (run_id, phase)
        )

    # ----- watermarks

    def set_watermark(
        self, clone_id: str, source: str, value: str, *, run_id: str | None = None
    ) -> None:
        """Write the watermark of one source of one clone. It replaces the earlier value."""
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO watermarks (clone_id, source, value, run_id, updated_at)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT (clone_id, source) DO UPDATE SET value = excluded.value,"
                " run_id = excluded.run_id, updated_at = excluded.updated_at",
                (clone_id, source, value, run_id, utc_now()),
            )

    def get_watermark(self, clone_id: str, source: str) -> str | None:
        row = self._one(
            "SELECT value FROM watermarks WHERE clone_id = ? AND source = ?", (clone_id, source)
        )
        return row["value"] if row is not None else None

    def list_watermarks(self, clone_id: str) -> dict[str, str]:
        rows = self._all("SELECT source, value FROM watermarks WHERE clone_id = ?", (clone_id,))
        return {row["source"]: row["value"] for row in rows}

    # ----- decisions

    def add_decision(
        self,
        clone_id: str,
        fingerprint: str,
        decision: str,
        *,
        evidence_hash: str | None = None,
        run_id: str | None = None,
    ) -> None:
        """Add a decision of the user about one action fingerprint. Earlier decisions stay."""
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO decisions (clone_id, fingerprint, decision, evidence_hash, run_id, time)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (clone_id, fingerprint, decision, evidence_hash, run_id, utc_now()),
            )

    def get_decision(self, clone_id: str, fingerprint: str) -> dict[str, Any] | None:
        """The newest decision for the fingerprint in this clone, or None."""
        return self._one(
            "SELECT * FROM decisions WHERE clone_id = ? AND fingerprint = ?"
            " ORDER BY id DESC LIMIT 1",
            (clone_id, fingerprint),
        )

    def list_decisions(self, clone_id: str) -> list[dict[str, Any]]:
        """All decisions of this clone, oldest first."""
        return self._all("SELECT * FROM decisions WHERE clone_id = ? ORDER BY id", (clone_id,))

    # ----- costs

    def set_cost(
        self,
        run_id: str,
        phase: str,
        *,
        currency: str,
        estimated: float | None = None,
        actual: float | None = None,
        price_date: str | None = None,
    ) -> None:
        """Write the cost of one phase. A value of None keeps the earlier estimate or actual cost."""
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO costs (run_id, phase, estimated, actual, currency, price_date)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (run_id, phase) DO UPDATE SET"
                " estimated = COALESCE(excluded.estimated, estimated),"
                " actual = COALESCE(excluded.actual, actual),"
                " currency = excluded.currency,"
                " price_date = COALESCE(excluded.price_date, price_date)",
                (run_id, phase, estimated, actual, currency, price_date),
            )

    def list_costs(self, run_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM costs WHERE run_id = ? ORDER BY rowid", (run_id,))
