"""Approvals and rejections of the user, kept across runs.

The key of all data is the ``clone_id``. Two clones of one remote do not
share decisions.

The fingerprint of an action is a hash of its operation, its kind, its
target and its content after whitespace is collapsed. The action identifier
of a run can change; the fingerprint is the same for the same change.

Two places keep the data:

- The ``decisions`` table of the state store (``StateStore.add_decision``).
  The newest row for a fingerprint gives its review state: ``pending``,
  ``approved`` or ``rejected``. The row also has the hash of the sorted
  evidence identifiers.
- One JSON file for each clone in ``state_dir()/decisions/``. It keeps the
  action data, the evidence identifiers, the reason of a rejection and the
  apply state of each fingerprint. Thus a later run can show a pending action
  again and does not pay for it again. The file is private to the user.

The review state and the apply state are separate fields.

This module changes no file of the target repository and starts no process.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, NamedTuple, Sequence

from dream import review, userdirs
from dream.errors import DreamError, UsageError
from dream.state import StateStore, utc_now

DECISIONS_VERSION = 1
DECISIONS_DIR = "decisions"

STATE_PENDING = review.STATE_PENDING
STATE_APPROVED = review.STATE_APPROVED
STATE_REJECTED = review.STATE_REJECTED
REVIEW_STATES = review.REVIEW_STATES

APPLY_NOT_APPLIED = "not_applied"
APPLY_APPLIED = "applied"
APPLY_FAILED = "failed"
APPLY_STATES = (APPLY_NOT_APPLIED, APPLY_APPLIED, APPLY_FAILED)


class FilterResult(NamedTuple):
    """The result of ``filter_rejected``: the actions to show and the removed actions."""

    kept: list[dict[str, Any]]
    removed: list[dict[str, Any]]


# ----- fingerprints


def normalize(text: Any) -> str:
    """Return the text with each run of whitespace collapsed to one space, without edges."""
    return " ".join(str(text or "").split())


def _content(action: Mapping[str, Any]) -> str:
    """Return the content of an action. Without ``content``, the added text of its diff."""
    content = action.get("content")
    if isinstance(content, str) and content:
        return content
    diff = action.get("diff")
    if isinstance(diff, str) and diff:
        return review._diff_texts(diff)[1]
    return ""


def fingerprint(action: Mapping[str, Any]) -> str:
    """Return the fingerprint of an action (SHA-256, hexadecimal)."""
    parts = [
        str(action.get("operation", "")),
        str(action.get("kind", "")),
        str(action.get("target", "")),
        normalize(_content(action)),
    ]
    data = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8", "surrogatepass")).hexdigest()


def evidence_ids(action: Mapping[str, Any]) -> list[str]:
    """Return the sorted evidence identifiers of an action, without duplicates."""
    return sorted({str(value) for value in action.get("evidence_ids") or ()})


def evidence_hash(action: Mapping[str, Any]) -> str:
    """Return the hash of the sorted evidence identifiers of an action."""
    data = json.dumps(evidence_ids(action), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8", "surrogatepass")).hexdigest()


# ----- the file of a clone


def _file(clone_id: str) -> Path:
    if not isinstance(clone_id, str) or not clone_id:
        raise DreamError("A clone identifier is necessary for the decisions.")
    base = userdirs.ensure_private(userdirs.ensure_private(userdirs.state_dir()) / DECISIONS_DIR)
    name = hashlib.sha256(clone_id.encode("utf-8", "surrogatepass")).hexdigest()
    return base / f"{name}.json"


def _load(clone_id: str) -> dict[str, Any]:
    path = _file(clone_id)
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return {"decisions_version": DECISIONS_VERSION, "clone_id": clone_id, "entries": {}}
    except (OSError, ValueError) as exc:
        raise DreamError(f"The tool cannot read the decisions file {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("clone_id") != clone_id or not isinstance(data.get("entries"), dict):
        raise DreamError(f"The decisions file {path} is not valid.")
    if not isinstance(data.get("decisions_version"), int) or data["decisions_version"] > DECISIONS_VERSION:
        raise DreamError(f"The decisions file {path} has a version that this version of dream does not know.")
    return data


def _save(clone_id: str, data: Mapping[str, Any]) -> None:
    path = _file(clone_id)
    try:
        encoded = (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode(
            "utf-8", "surrogatepass"
        )
    except (TypeError, ValueError) as exc:
        raise DreamError(f"The decisions are not JSON data: {exc}") from exc
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise DreamError(f"The tool cannot write the decisions file {path}: {exc}") from exc
    if os.name == "posix":
        os.chmod(path, 0o600)


@contextmanager
def _opened(store: StateStore | None) -> Iterator[StateStore]:
    if store is not None:
        yield store
        return
    with StateStore() as own:
        yield own


def _entry(action: Mapping[str, Any], run_id: str | None, old: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return the stored entry of an action. The apply state of an old entry stays."""
    old = old or {}
    return {
        "fingerprint": fingerprint(action),
        "action_id": str(action.get("action_id", "")),
        "action": dict(action),
        "evidence_ids": evidence_ids(action),
        "evidence_hash": evidence_hash(action),
        "review_state": STATE_PENDING,
        "apply_state": old.get("apply_state", APPLY_NOT_APPLIED),
        "reason": "",
        "run_id": run_id,
        "first_seen": old.get("first_seen") or utc_now(),
        "updated_at": utc_now(),
    }


# ----- the actions of a run


def _clone_id(run: Any) -> str:
    clone_id = run.row().get("clone_id")
    if not isinstance(clone_id, str) or not clone_id:
        raise DreamError(f"The run {run.run_id} has no clone identifier.")
    return clone_id


def run_actions(run: Any) -> list[dict[str, Any]]:
    """Return the validated actions of a run from its ``validation.json``, or an empty list."""
    path = Path(run.directory) / review.VALIDATION_FILE
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise DreamError(f"The tool cannot read the file {path}: {exc}") from exc
    validated = (data.get("validation") or {}).get("validated") if isinstance(data, dict) else None
    if not isinstance(validated, list):
        return []
    return [dict(item) for item in validated if isinstance(item, Mapping) and isinstance(item.get("action_id"), str)]


def _known_actions(run: Any, clone_id: str) -> dict[str, dict[str, Any]]:
    """Return the actions that a decision about this run can name: identifier -> action.

    These are the actions of the run and the pending actions of the clone.
    """
    known: dict[str, dict[str, Any]] = {}
    for entry in _load(clone_id)["entries"].values():
        if entry.get("review_state") == STATE_PENDING and isinstance(entry.get("action"), dict):
            known[entry["action_id"]] = dict(entry["action"])
    for action in run_actions(run):
        known[action["action_id"]] = action
    return known


def record_proposed(run: Any, actions: Sequence[Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Keep the proposed actions of a run as ``pending``. Return the new pending actions.

    Without ``actions``, the function reads the validated actions of the run.
    An action that the user approved or rejected keeps its decision. A pending
    action gets the data of this run.
    """
    clone_id = _clone_id(run)
    if actions is None:
        actions = run_actions(run)
    data = _load(clone_id)
    entries = data["entries"]
    added: list[dict[str, Any]] = []
    for action in actions:
        key = fingerprint(action)
        newest = run.store.get_decision(clone_id, key)
        if newest is not None and newest["decision"] == STATE_APPROVED:
            continue
        if (
            newest is not None
            and newest["decision"] == STATE_REJECTED
            and not _has_new_evidence(action, entries.get(key), newest)
        ):
            continue
        entries[key] = _entry(action, run.run_id, entries.get(key))
        if newest is None or newest["decision"] != STATE_PENDING:
            run.store.add_decision(
                clone_id, key, STATE_PENDING, evidence_hash=evidence_hash(action), run_id=run.run_id
            )
            added.append(dict(action))
    _save(clone_id, data)
    return added


def _decide(run: Any, action_ids: Iterable[str], decision: str, reason: str) -> list[str]:
    ids = list(dict.fromkeys(str(value) for value in action_ids))
    if not ids:
        raise UsageError("Give at least one action identifier.")
    clone_id = _clone_id(run)
    known = _known_actions(run, clone_id)
    if decision == STATE_APPROVED:
        review.decide({}, list(known.values()), approve=ids)
    else:
        review.decide({}, list(known.values()), reject=ids)
    data = _load(clone_id)
    entries = data["entries"]
    keys: list[str] = []
    for identifier in ids:
        action = known[identifier]
        key = fingerprint(action)
        entry = _entry(action, run.run_id, entries.get(key))
        entry["review_state"] = decision
        entry["reason"] = str(reason or "")
        entries[key] = entry
        keys.append(key)
    # The file comes first. A process that stops after it leaves the old state in the store.
    _save(clone_id, data)
    for identifier, key in zip(ids, keys):
        run.store.add_decision(
            clone_id, key, decision, evidence_hash=evidence_hash(known[identifier]), run_id=run.run_id
        )
    return keys


def approve(run: Any, action_ids: Iterable[str]) -> list[str]:
    """Record the approval of the actions. Return their fingerprints.

    An unknown identifier or a recommendation raises ``UsageError``.
    """
    return _decide(run, action_ids, STATE_APPROVED, "")


def reject(run: Any, action_ids: Iterable[str], reason: str = "") -> list[str]:
    """Record the rejection of the actions with a reason. Return their fingerprints."""
    return _decide(run, action_ids, STATE_REJECTED, reason)


# ----- queries


def _states(store: StateStore, clone_id: str) -> dict[str, dict[str, Any]]:
    """Return the newest decision row of each fingerprint of the clone."""
    newest: dict[str, dict[str, Any]] = {}
    for row in store.list_decisions(clone_id):
        newest[row["fingerprint"]] = row
    return newest


def entries(clone_id: str, *, store: StateStore | None = None) -> list[dict[str, Any]]:
    """Return the stored entries of the clone. The review state comes from the state store."""
    with _opened(store) as opened:
        newest = _states(opened, clone_id)
    result = []
    for key, entry in _load(clone_id)["entries"].items():
        row = newest.get(key)
        item = dict(entry)
        if row is not None:
            item["review_state"] = row["decision"]
        result.append(item)
    return result


def pending(clone_id: str, *, store: StateStore | None = None) -> list[dict[str, Any]]:
    """Return the actions of the clone that the user did not decide, oldest first."""
    items = [entry for entry in entries(clone_id, store=store) if entry["review_state"] == STATE_PENDING]
    items.sort(key=lambda entry: (entry.get("first_seen") or "", entry["fingerprint"]))
    return [dict(entry["action"]) for entry in items]


def filter_rejected(
    actions: Sequence[Mapping[str, Any]], clone_id: str, *, store: StateStore | None = None
) -> FilterResult:
    """Remove each action whose fingerprint the user rejected in this clone.

    An action stays when its evidence has at least one identifier that the
    rejected action did not have. ``removed`` lets the report count the
    removed actions.
    """
    with _opened(store) as opened:
        newest = _states(opened, clone_id)
    stored = _load(clone_id)["entries"]
    kept: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for action in actions:
        key = fingerprint(action)
        row = newest.get(key)
        if row is None or row["decision"] != STATE_REJECTED:
            kept.append(dict(action))
            continue
        (kept if _has_new_evidence(action, stored.get(key), row) else removed).append(dict(action))
    return FilterResult(kept, removed)


def _has_new_evidence(action: Mapping[str, Any], entry: Any, row: Mapping[str, Any]) -> bool:
    """Return True when the action has an evidence identifier that the decided action did not have."""
    if isinstance(entry, Mapping) and isinstance(entry.get("evidence_ids"), list):
        return bool(set(evidence_ids(action)) - set(entry["evidence_ids"]))
    # Only the hash is known: other evidence counts as new evidence.
    return row.get("evidence_hash") != evidence_hash(action)


def set_apply_state(clone_id: str, fingerprints: Iterable[str], apply_state: str) -> None:
    """Set the apply state of stored actions. The review state does not change."""
    if apply_state not in APPLY_STATES:
        raise DreamError(f"{apply_state!r} is not an apply state. The states are: {', '.join(APPLY_STATES)}.")
    data = _load(clone_id)
    for key in fingerprints:
        entry = data["entries"].get(key)
        if entry is None:
            raise DreamError(f"The clone has no stored action with the fingerprint {key}.")
        entry["apply_state"] = apply_state
        entry["updated_at"] = utc_now()
    _save(clone_id, data)
