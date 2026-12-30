"""Apply the approved actions of a run after a new validation.

``apply`` is the only code path that writes into a target repository. Its
rules:

- The user must select the actions: a list of action identifiers, or
  ``all_approved=True``. With no selection the function raises
  ``UsageError``. Each selected action must be approved.
- The function takes the repository lock before it reads or writes a target.
  It compares the SHA-256 of each target with the expected preimage hash. If
  a target changed, it refuses with ``StaleError``. A changed HEAD alone is
  not a refusal when all target hashes still match.
- The actions are applied in the order of their dependencies. A dependency
  must be in the selection or applied before.
- All or nothing: the new content goes to temporary files first. Then the
  targets are replaced. If one step fails, the function restores the files
  that it replaced. A copy of each old file stays in
  ``runs/<run id>/backup/``.
- The function writes only inside the allowed paths, through
  ``pathsafe.resolve_inside``. It never writes a ``recommend`` action.
- The function never runs ``git add``, ``git commit`` or ``git push``. The
  only process that it starts is ``git ls-files`` with fixed arguments. It
  never writes to a native agent memory store and never runs a script of the
  target repository.
- After the write, it checks the relative links in the changed files and
  reports an index file of the memory files that can be stale.
- It records the before hash and the after hash of each file and the
  approvals in the manifest of the run.
"""
from __future__ import annotations

import hashlib
import os
import posixpath
import secrets
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple, Sequence

from dream import decisions, engine, locks, pathsafe, phases, prose, review, userdirs, validation
from dream.errors import DreamError, StaleError, UsageError

BACKUP_DIR = "backup"

INDEX_NAMES = ("AGENTS.md", "README.md", "INDEX.md", "index.md", "MEMORY.md", "_index.md")
"""The names of the files that can be an index of the memory files."""

_CHANGE_KINDS = ("add", "modify", "remove", "move")
_MAX_INDEX_BYTES = 1024 * 1024

# The file operations. Tests replace them to make a failure in the middle of an apply.
_replace = os.replace
_unlink = os.unlink


class ApplyResult(NamedTuple):
    """The result of ``apply``."""

    run_id: str
    applied: list[str]
    files: list[dict[str, Any]]
    backup_dir: Path | None
    rollback: list[str]
    link_warnings: list[dict[str, str]]
    index_warnings: list[dict[str, str]]
    head_changed: bool
    run_state: str
    dry_run: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return the result as JSON data."""
        return {
            "run_id": self.run_id,
            "applied": list(self.applied),
            "files": [dict(item) for item in self.files],
            "backup_dir": str(self.backup_dir) if self.backup_dir is not None else None,
            "rollback": list(self.rollback),
            "link_warnings": [dict(item) for item in self.link_warnings],
            "index_warnings": [dict(item) for item in self.index_warnings],
            "head_changed": self.head_changed,
            "run_state": self.run_state,
            "dry_run": self.dry_run,
        }


class _Plan(NamedTuple):
    """The file work of one action, computed before any write."""

    action: dict[str, Any]
    kind: str
    target: str
    path: str
    new_target: str
    new_path: str
    old_bytes: bytes | None
    old_mode: int | None
    new_bytes: bytes | None


# ----- small helpers


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_new(path: str, data: bytes, mode: int) -> None:
    """Write ``data`` to a new file. The file must not exist."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    if os.name == "posix":
        os.chmod(path, mode)


def _restore(path: str, data: bytes, mode: int | None) -> None:
    """Write ``data`` back to ``path`` through a temporary file in the same directory."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = _temp_name(path)
    _write_new(tmp, data, mode if mode is not None else 0o644)
    os.replace(tmp, path)


def _temp_name(path: str) -> str:
    head, name = os.path.split(path)
    return os.path.join(head, f".{name}.{secrets.token_hex(4)}.dream-tmp")


def _quote(path: str) -> str:
    return f'"{path}"' if any(char.isspace() for char in path) else path


# ----- the selection


def _run_actions(run: Any) -> dict[str, dict[str, Any]]:
    actions = decisions.run_actions(run)
    return {action["action_id"]: action for action in actions}


def _is_applicable(action: Mapping[str, Any]) -> bool:
    return (
        bool(action.get("applicable"))
        and action.get("kind") in _CHANGE_KINDS
        and action.get("kind") != validation.KIND_RECOMMEND
    )


def _review_state(action: Mapping[str, Any], states: Mapping[str, str], run: Any, clone_id: str) -> str:
    """Return the review state of an action: from ``actions.json``, else from the decisions."""
    state = states.get(action["action_id"], review.STATE_PENDING)
    if state != review.STATE_PENDING or prose.document(action["target"]):
        return state
    row = run.store.get_decision(clone_id, decisions.fingerprint(action))
    if row is not None and row.get("decision") in review.REVIEW_STATES:
        return row["decision"]
    return state


def _applied_before(run: Any, clone_id: str, actions: Mapping[str, Mapping[str, Any]]) -> set[str]:
    """Return the identifiers of the actions of the run that an earlier apply applied."""
    done: set[str] = set()
    for item in run.manifest().get("approvals") or ():
        if isinstance(item, Mapping) and item.get("applied") is True and isinstance(item.get("action_id"), str):
            done.add(item["action_id"])
    applied_keys = {
        entry["fingerprint"]
        for entry in decisions.entries(clone_id, store=run.store)
        if entry.get("apply_state") == decisions.APPLY_APPLIED
    }
    for identifier, action in actions.items():
        if decisions.fingerprint(action) in applied_keys:
            done.add(identifier)
    return done


def _order(selected: Sequence[str], actions: Mapping[str, Mapping[str, Any]], done: set[str]) -> list[str]:
    """Return the selected identifiers in the order of their dependencies.

    A dependency that is not in the selection and not applied before raises
    ``UsageError``. A cycle raises ``DreamError``.
    """
    chosen = set(selected)
    missing: list[str] = []
    for identifier in selected:
        for other in actions[identifier].get("depends_on_ids") or ():
            if other not in chosen and other not in done:
                missing.append(f"{identifier} needs {other}")
    if missing:
        raise UsageError(
            "An action depends on an action that is not in the selection and not applied: "
            + "; ".join(missing)
            + ". Select the dependency too."
        )
    ordered: list[str] = []
    placed: set[str] = set()
    remaining = list(selected)
    while remaining:
        progress = False
        for identifier in list(remaining):
            needs = [other for other in actions[identifier].get("depends_on_ids") or () if other in chosen]
            if all(other in placed for other in needs):
                ordered.append(identifier)
                placed.add(identifier)
                remaining.remove(identifier)
                progress = True
        if not progress:
            raise DreamError("The dependencies of the selected actions make a cycle: " + ", ".join(remaining))
    return ordered


# ----- paths and the new validation


def _safe_path(real_root: str, text: Any, patterns: Sequence[str]) -> tuple[str, str]:
    """Check a target path again. Return the normal form (with ``/``) and the real path."""
    if not isinstance(text, str) or not text:
        raise DreamError("An action has no target path.")
    resolved = str(pathsafe.resolve_inside(real_root, text))
    lexical = os.path.normpath(os.path.join(real_root, text))
    if os.path.normcase(resolved) != os.path.normcase(lexical):
        raise DreamError(f"The path has a symlink in it: {text}")
    relative = Path(os.path.relpath(resolved, real_root)).as_posix()
    parts = relative.split("/")
    if relative == "." or parts[0] == ".." or any(part.casefold() == ".git" for part in parts):
        raise DreamError(f"The path is not a file that the tool can change: {text}")
    why = validation.governance_reason(relative)
    if why:
        raise DreamError(f"{relative} is {why}. The tool does not change it.")
    if not validation.is_allowed_path(relative, patterns) or not prose.eligible(relative, patterns[0]):
        raise DreamError(f"The path is not in the allowed paths: {relative}. The tool does not write it.")
    return relative, resolved


def _read_target(path: str, relative: str) -> tuple[bytes, int]:
    """Read the current bytes and the mode of a target. A missing or special file is stale."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise StaleError(f"{relative}: the file does not exist now") from None
    except OSError as exc:
        raise DreamError(f"The tool cannot read {relative}: {exc.strerror or exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise StaleError(f"{relative}: the target is not a regular file now")
    try:
        with open(path, "rb") as handle:
            return handle.read(), stat.S_IMODE(info.st_mode)
    except OSError as exc:
        raise DreamError(f"The tool cannot read {relative}: {exc.strerror or exc}") from exc


def _plan(action: dict[str, Any], real_root: str, patterns: Sequence[str]) -> tuple[_Plan | None, str]:
    """Compute the file work of one action. Return ``(plan, "")`` or ``(None, stale reason)``."""
    kind = action.get("kind")
    target, path = _safe_path(real_root, action.get("target"), patterns)
    new_target = new_path = ""
    if kind == "move":
        new_target, new_path = _safe_path(real_root, action.get("new_target"), patterns)
    content = action.get("content")
    old_bytes: bytes | None = None
    old_mode: int | None = None
    new_bytes: bytes | None = None
    try:
        if kind == "add":
            if os.path.lexists(path):
                return None, f"{target}: the file exists now"
        else:
            expected = action.get("preimage_sha256")
            if not isinstance(expected, str) or not expected:
                raise DreamError(f"The action {action['action_id']} has no expected preimage hash.")
            old_bytes, old_mode = _read_target(path, target)
            if _sha256(old_bytes) != expected:
                return None, f"{target}: the file changed since the dream"
        if kind == "move" and os.path.lexists(new_path):
            return None, f"{new_target}: the file exists now"
    except StaleError as exc:
        return None, str(exc)
    if kind in ("add", "modify"):
        if not isinstance(content, str) or not content:
            raise DreamError(f"The action {action['action_id']} has no content.")
        diff = action.get("diff")
        if kind == "modify" and isinstance(diff, str) and diff and old_bytes is not None:
            old_text = old_bytes.decode("utf-8")
            if validation.apply_diff(old_text, diff) != content:
                raise DreamError(f"The diff of the action {action['action_id']} does not give its content.")
        new_bytes = content.encode("utf-8")
    elif kind == "move":
        new_bytes = old_bytes
    if (old_mode or 0) & 0o111 or prose.protected_text(
        (old_bytes or b"").decode("utf-8"), (new_bytes or b"").decode("utf-8")
    ):
        raise DreamError(f"{target}: executable text, generated indexes and shared rules are protected.")
    if action["action_id"] != validation.action_id(action["operation"], kind, target, content, new_target):
        raise DreamError("The action no longer matches the reviewed identifier.")
    return _Plan(action, str(kind), target, path, new_target, new_path, old_bytes, old_mode, new_bytes), ""


# ----- the write


class _Journal:
    """The file changes of one apply, so that a failure can undo them."""

    def __init__(self) -> None:
        self.temps: list[str] = []
        self.dirs: list[str] = []
        self.undo: list[tuple[str, str, bytes | None, int | None]] = []

    def make_dirs(self, directory: str) -> None:
        missing: list[str] = []
        current = directory
        while not os.path.isdir(current):
            missing.append(current)
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
        for item in reversed(missing):
            os.mkdir(item)
            self.dirs.append(item)

    def temp(self, path: str, data: bytes, mode: int) -> str:
        self.make_dirs(os.path.dirname(path))
        name = _temp_name(path)
        _write_new(name, data, mode)
        self.temps.append(name)
        return name

    def rollback(self) -> list[str]:
        """Undo the changes in reverse order. Return the problems that stay."""
        problems: list[str] = []
        for action, path, data, mode in reversed(self.undo):
            try:
                if action == "delete":
                    if os.path.lexists(path):
                        os.unlink(path)
                else:
                    _restore(path, data or b"", mode)
            except OSError as exc:
                problems.append(f"{path}: {exc.strerror or exc}")
        self.cleanup()
        for directory in reversed(self.dirs):
            try:
                os.rmdir(directory)
            except OSError:
                pass
        return problems

    def cleanup(self) -> None:
        for name in self.temps:
            try:
                if os.path.lexists(name):
                    os.unlink(name)
            except OSError:
                pass


def _new_mode(old_mode: int | None) -> int:
    return old_mode if old_mode is not None else 0o644


def _write_backup(directory: Path, plans: Sequence[_Plan]) -> None:
    """Keep a copy of each old file in the backup directory. The copies are private."""
    for plan in plans:
        if plan.old_bytes is None:
            continue
        path = directory.joinpath(*plan.target.split("/"))
        current = directory
        for part in plan.target.split("/")[:-1]:
            current = userdirs.ensure_private(current / part)
        if path.exists():
            continue
        try:
            _write_new(str(path), plan.old_bytes, 0o600)
        except OSError as exc:
            raise DreamError(f"The tool cannot write the backup {path}: {exc}") from exc


def _execute(plans: Sequence[_Plan]) -> None:
    """Write all temporary files, then replace the targets. Undo all on a failure."""
    journal = _Journal()
    try:
        staged: list[tuple[_Plan, str | None]] = []
        for plan in plans:
            if plan.kind in ("add", "modify"):
                staged.append((plan, journal.temp(plan.path, plan.new_bytes or b"", _new_mode(plan.old_mode))))
            elif plan.kind == "move":
                staged.append((plan, journal.temp(plan.new_path, plan.new_bytes or b"", _new_mode(plan.old_mode))))
            else:
                staged.append((plan, None))
        for plan, tmp in staged:
            if plan.kind == "add":
                journal.undo.append(("delete", plan.path, None, None))
                _replace(tmp, plan.path)
            elif plan.kind == "modify":
                journal.undo.append(("restore", plan.path, plan.old_bytes, plan.old_mode))
                _replace(tmp, plan.path)
            elif plan.kind == "remove":
                journal.undo.append(("restore", plan.path, plan.old_bytes, plan.old_mode))
                _unlink(plan.path)
            else:
                journal.undo.append(("delete", plan.new_path, None, None))
                _replace(tmp, plan.new_path)
                journal.undo.append(("restore", plan.path, plan.old_bytes, plan.old_mode))
                _unlink(plan.path)
    except BaseException as exc:
        problems = journal.rollback()
        if problems:
            raise DreamError(
                f"The apply failed ({exc}). The tool could not restore all files: "
                + "; ".join(problems)
                + ". Use the backup directory of the run."
            ) from exc
        if isinstance(exc, DreamError):
            raise DreamError(f"The apply failed: {exc}. The tool restored all files.", exc.exit_code) from exc
        if isinstance(exc, OSError):
            raise DreamError(f"The apply failed: {exc}. The tool restored all files.") from exc
        raise
    journal.cleanup()


# ----- the checks after the write


def link_warnings(plans: Sequence[_Plan], real_root: str) -> list[dict[str, str]]:
    """Return a warning for each relative link in a changed file to a file that does not exist."""
    found: list[dict[str, str]] = []
    for plan in plans:
        if plan.kind == "remove" or plan.new_bytes is None:
            continue
        where = plan.new_target if plan.kind == "move" else plan.target
        text = plan.new_bytes.decode("utf-8", "replace")
        for item in validation._link_warnings(text, where, real_root, frozenset()):
            found.append({"path": where, "code": item["code"], "message": item["message"]})
    return found


def _lists_memory_files(text: str, directory: str, names: Iterable[str], real_root: str) -> bool:
    wanted = set(names)
    try:
        wanted.update(
            entry.name
            for entry in os.scandir(os.path.join(real_root, *directory.split("/")))
            if entry.is_file(follow_symlinks=False) and entry.name not in INDEX_NAMES
        )
    except OSError:
        pass
    return any(name and name in text for name in wanted)


def index_warnings(plans: Sequence[_Plan], real_root: str) -> list[dict[str, str]]:
    """Report generated indexes and nearby indexes that list changed files.

    The function reads the index files. It runs no script of the target repository.
    """
    changed: set[str] = set()
    for plan in plans:
        changed.update(path for path in (plan.target, plan.new_target) if path)
    found: dict[str, dict[str, str]] = {}
    for path in sorted(changed):
        directory = posixpath.dirname(path)
        while True:
            for name in INDEX_NAMES:
                index = posixpath.join(directory, name)
                if index in changed or index in found:
                    continue
                full = os.path.join(real_root, *index.split("/"))
                try:
                    info = os.lstat(full)
                    if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_INDEX_BYTES:
                        continue
                    with open(full, "rb") as handle:
                        text = handle.read().decode("utf-8", "replace")
                except OSError:
                    continue
                names = [posixpath.basename(item) for item in changed] + [posixpath.relpath(item, directory) for item in changed]
                # A generated index can still be empty when its first topic arrives.
                if prose.generated_index(text):
                    found[index] = {
                        "path": index,
                        "message": (
                            f"Generated index {index} can be stale. After parallel edits, have one owner "
                            "rebuild and check it from the source files. Dream ran no generator."
                        ),
                    }
                elif directory and _lists_memory_files(text, directory, names, real_root):
                    found[index] = {
                        "path": index,
                        "message": (
                            f"The index {index} lists related files. It can be stale after this apply. "
                            "Update it with the tool of the repository. dream did not run a script."
                        ),
                    }
            if not directory:
                break
            directory = posixpath.dirname(directory)
    return list(found.values())


def rollback_lines(plans: Sequence[_Plan], backup: Path | None, tracked: Any) -> list[str]:
    """Return the rollback instructions: the backup directory and the Git command."""
    restore: list[str] = []
    delete: list[str] = []
    for plan in plans:
        if plan.kind == "add":
            delete.append(plan.target)
            continue
        if plan.kind == "move":
            delete.append(plan.new_target)
        if tracked.contains(plan.target):
            restore.append(plan.target)
    lines: list[str] = []
    if backup is not None:
        lines.append(f"Backup of the old files: {backup}")
    if restore:
        lines.append("Restore the tracked files: git checkout -- " + " ".join(_quote(path) for path in restore))
    untracked = [plan.target for plan in plans if plan.kind != "add" and not tracked.contains(plan.target)]
    if untracked:
        lines.append("Copy these files back from the backup directory: " + " ".join(_quote(path) for path in untracked))
    if delete:
        lines.append("Delete the new files: " + " ".join(_quote(path) for path in delete))
    lines.append("dream did not commit. Examine the change with git diff and git status.")
    return lines


# ----- the main function


def apply(
    run: Any,
    action_ids: Iterable[str] | None,
    identity: Any,
    *,
    all_approved: bool = False,
    config: Any = None,
    dry_run: bool = False,
) -> ApplyResult:
    """Apply the selected approved actions of ``run`` to the repository of ``identity``.

    ``action_ids`` is the list of action identifiers to apply, or ``None``
    with ``all_approved=True``. ``identity`` is the ``RepoIdentity`` of the
    repository now. ``config`` gives the allowed paths (the memory directory
    and ``[apply] allowed_paths``). With ``dry_run=True`` the function does
    all checks and writes nothing.

    Raise ``UsageError`` for a wrong selection, an action that is not
    approved, or a missing dependency. Raise ``StaleError`` when a target
    changed. Raise ``DreamError`` for other failures; after a failure in the
    middle of the write, all files are restored.
    """
    ids = list(dict.fromkeys(str(value) for value in action_ids)) if action_ids is not None else []
    if all_approved and ids:
        raise UsageError("Give a list of action identifiers or --all-approved, not both.")
    if not all_approved and not ids:
        raise UsageError("Select the actions to apply: --actions ID[,ID...] or --all-approved.")

    clone_id = run.row().get("clone_id")
    if not isinstance(clone_id, str) or not clone_id:
        raise DreamError(f"The run {run.run_id} has no clone identifier.")
    if getattr(identity, "clone_id", None) != clone_id:
        raise UsageError(f"The run {run.run_id} does not belong to this repository.")
    real_root = os.path.realpath(os.fspath(identity.root))
    patterns = validation.allowed_patterns(config)

    with locks.repo_lock(clone_id):
        state = run.state
        if state == engine.APPLIED:
            raise DreamError(f"The run {run.run_id} is applied already. Start a new dream.")
        if state != engine.READY_FOR_REVIEW:
            raise DreamError(f"The run {run.run_id} is in the state '{state}'. Only a run that is ready for review can be applied.")
        actions = _run_actions(run)
        states = review.read_states(run.directory)
        review_states = {key: _review_state(action, states, run, clone_id) for key, action in actions.items()}
        done = _applied_before(run, clone_id, actions)

        if all_approved:
            ids = [
                key
                for key, action in actions.items()
                if _is_applicable(action) and review_states[key] == review.STATE_APPROVED and key not in done
            ]
            if not ids:
                raise UsageError("The run has no approved action that is not applied. Approve actions with dream review.")
        unknown = [key for key in ids if key not in actions]
        if unknown:
            raise UsageError("The run has no action with the identifier: " + ", ".join(unknown))
        recommendations = [key for key in ids if not _is_applicable(actions[key])]
        if recommendations:
            raise UsageError("The tool never applies a recommendation: " + ", ".join(recommendations))
        not_approved = [key for key in ids if review_states[key] != review.STATE_APPROVED]
        if not_approved:
            raise UsageError(
                "These actions are not approved: "
                + ", ".join(not_approved)
                + ". Approve them with dream review --approve first."
            )
        again = [key for key in ids if key in done]
        if again:
            raise UsageError("These actions are applied already: " + ", ".join(again))

        ordered = _order(ids, actions, done)
        plans: list[_Plan] = []
        stale: list[str] = []
        for key in ordered:
            plan, reason = _plan(actions[key], real_root, patterns)
            if plan is None:
                stale.append(f"{key} ({reason})")
            else:
                plans.append(plan)
        if stale:
            raise StaleError(
                "A target changed after the dream. The tool applied nothing: "
                + "; ".join(stale)
                + ". Run a new dream."
            )
        documents = [p for p in plans if prose.document(p.target) or prose.document(p.new_target)]
        if documents:
            inputs = phases.document_inputs(run)
            for plan in documents:
                action = plan.action
                record = inputs.get(action["index"], {}).get(plan.target)
                problem = validation.document_problem(
                    action, plan.target, (plan.old_bytes or b"").decode("utf-8"), patterns, record
                )
                if problem:
                    raise DreamError(f"{plan.target}: {problem}")
        used: dict[str, str] = {}
        for plan in plans:
            for path in filter(None, (plan.target, plan.new_target)):
                key = os.path.normcase(path)
                if key in used:
                    raise UsageError(
                        f"The actions {used[key]} and {plan.action['action_id']} change the same path {path}. "
                        "Apply one of them and run a new dream for the other."
                    )
                used[key] = plan.action["action_id"]

        # A changed HEAD alone is no refusal: the hash of each target was compared above.
        old_head = run.manifest().get("head")
        head_changed = bool(old_head) and old_head != getattr(identity, "head", None)
        tracked = validation._TrackedFiles(real_root)
        if dry_run:
            return ApplyResult(
                run_id=run.run_id,
                applied=[],
                files=[],
                backup_dir=None,
                rollback=[],
                link_warnings=[],
                index_warnings=[],
                head_changed=head_changed,
                run_state=state,
                dry_run=True,
            )
        # Read the Git state before the write, so that the rollback command names the tracked files.
        for plan in plans:
            tracked.contains(plan.target)

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
        backup_root = userdirs.ensure_private(Path(run.directory) / BACKUP_DIR)
        backup = userdirs.ensure_private(backup_root / stamp)
        _write_backup(backup, plans)

        _execute(plans)

        files: list[dict[str, Any]] = []
        for plan in plans:
            before = _sha256(plan.old_bytes) if plan.old_bytes is not None else None
            if plan.kind == "move":
                files.append({"path": plan.target, "before": before, "after": None})
                files.append({"path": plan.new_target, "before": None, "after": _sha256(plan.new_bytes or b"")})
            elif plan.kind == "remove":
                files.append({"path": plan.target, "before": before, "after": None})
            else:
                files.append({"path": plan.target, "before": before, "after": _sha256(plan.new_bytes or b"")})
        for item in files:
            run.record_applied(item["path"], item["before"], item["after"])
        moment = _now()
        run.record_approvals(
            {
                "action_id": plan.action["action_id"],
                "fingerprint": decisions.fingerprint(plan.action),
                "review_state": review.STATE_APPROVED,
                "applied": True,
                "applied_at": moment,
            }
            for plan in plans
        )
        stored = {entry["fingerprint"] for entry in decisions.entries(clone_id, store=run.store)}
        keys = [decisions.fingerprint(plan.action) for plan in plans]
        known = [key for key in keys if key in stored]
        if known:
            decisions.set_apply_state(clone_id, known, decisions.APPLY_APPLIED)

        applied_now = [plan.action["action_id"] for plan in plans]
        finished = done | set(applied_now)
        open_actions = [
            key
            for key, action in actions.items()
            if _is_applicable(action) and review_states[key] != review.STATE_REJECTED and key not in finished
        ]
        if not open_actions:
            run.transition(engine.APPLIED)

        return ApplyResult(
            run_id=run.run_id,
            applied=applied_now,
            files=files,
            backup_dir=backup,
            rollback=rollback_lines(plans, backup, tracked),
            link_warnings=link_warnings(plans, real_root),
            index_warnings=index_warnings(plans, real_root),
            head_changed=head_changed,
            run_state=run.state,
        )
