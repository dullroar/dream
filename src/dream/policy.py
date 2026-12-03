"""Authorization of cloud submission. The default is to deny.

The authorizations are in `policy.toml` in `userdirs.config_dir()`. The file is private to the
user (mode 0600 on POSIX). One entry authorizes one local clone. The key is the `clone_id`.
A remote name or a remote URL is never a key: a second clone of the same remote has no entry.

Only `authorize` and `revoke` write the file. No function here reads a file of a repository.
Thus no value in a repository configuration and no model output can add or change an entry.
"""
from __future__ import annotations

import datetime
import os
import re
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from dream import userdirs
from dream.config import PROVIDERS
from dream.errors import DreamError, NotAuthorizedError, UsageError

POLICY_FILE_NAME = "policy.toml"
POLICY_VERSION = 1
CLASSIFICATIONS = ("personal", "work", "public")

# A source that the user must permit before the tool sends it. The session transcripts are the
# example: `dream authorize --allow-transcripts` adds this name to the entry.
SOURCE_TRANSCRIPTS = "transcripts"

# This version never uses records of another repository. No function here can change this value.
CROSS_REPOSITORY_CONTEXT = False

_ENTRY_KEYS = ("clone_id", "root", "providers", "classification", "sources", "date")
_CLONE_ID = re.compile(r"[0-9A-Za-z_.-]{1,128}")
_SOURCE_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


@dataclass(frozen=True)
class Authorization:
    """The permission of the user to send data of one local clone."""

    clone_id: str
    root: str
    providers: tuple[str, ...]
    classification: str
    sources: tuple[str, ...]
    date: str


def policy_path() -> Path:
    """Return the path of the policy file. The file can be absent."""
    return userdirs.config_dir() / POLICY_FILE_NAME


def cross_repository_context() -> bool:
    """Return false. This version never reads records of another repository."""
    return CROSS_REPOSITORY_CONTEXT


def _bad(problem: str) -> UsageError:
    return UsageError(
        f"{POLICY_FILE_NAME}: {problem}. The tool denies all submissions until the file is correct. "
        "Correct the file or delete it, then run 'dream authorize' again."
    )


def _string_list(value: Any, key: str, pattern: re.Pattern[str] | None, allowed: tuple[str, ...] | None) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _bad(f"key '{key}' must be a list of strings")
    for item in value:
        if allowed is not None and item not in allowed:
            raise _bad(f"key '{key}' has a value that is not known")
        if pattern is not None and pattern.fullmatch(item) is None:
            raise _bad(f"key '{key}' has a value that is not a valid name")
    return tuple(dict.fromkeys(value))


def _entry_from_table(table: Any) -> Authorization:
    if not isinstance(table, dict):
        raise _bad("each authorization must be a table")
    for key in table:
        if key not in _ENTRY_KEYS:
            raise _bad("an authorization has a key that is not known")
    for key in _ENTRY_KEYS:
        if key not in table:
            raise _bad(f"an authorization has no key '{key}'")
    clone_id = table["clone_id"]
    if not isinstance(clone_id, str) or _CLONE_ID.fullmatch(clone_id) is None:
        raise _bad("key 'clone_id' is not a valid identifier")
    if not isinstance(table["root"], str):
        raise _bad("key 'root' must be a string")
    if table["classification"] not in CLASSIFICATIONS:
        raise _bad("key 'classification' must be one of: " + ", ".join(CLASSIFICATIONS))
    date = table["date"]
    if isinstance(date, datetime.date) and not isinstance(date, datetime.datetime):
        date = date.isoformat()
    if not isinstance(date, str) or not _is_date(date):
        raise _bad("key 'date' must be a date in the form YYYY-MM-DD")
    return Authorization(
        clone_id=clone_id,
        root=table["root"],
        providers=_string_list(table["providers"], "providers", None, PROVIDERS),
        classification=table["classification"],
        sources=_string_list(table["sources"], "sources", _SOURCE_NAME, None),
        date=date,
    )


def _is_date(text: str) -> bool:
    try:
        return datetime.date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def load(path: Path | None = None) -> dict[str, Authorization]:
    """Read the policy file. Return the entries by `clone_id`. A missing file gives no entry.

    Raise UsageError when the file is not valid. The tool then denies: it does not guess.
    """
    if path is None:
        path = policy_path()
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise _bad(f"the file is not valid TOML ({exc})") from exc
    except OSError as exc:
        raise _bad(f"cannot read the file ({exc.strerror or exc})") from exc
    for key in data:
        if key not in ("version", "authorization"):
            raise _bad("the file has a key that is not known")
    version = data.get("version")
    if isinstance(version, bool) or version != POLICY_VERSION:
        raise _bad(f"key 'version' must be {POLICY_VERSION}")
    tables = data.get("authorization", [])
    if not isinstance(tables, list):
        raise _bad("key 'authorization' must be an array of tables")
    entries: dict[str, Authorization] = {}
    for table in tables:
        entry = _entry_from_table(table)
        if entry.clone_id in entries:
            raise _bad("two authorizations have the same 'clone_id'")
        entries[entry.clone_id] = entry
    return entries


def find(clone_id: str, path: Path | None = None) -> Authorization | None:
    """Return the entry of the clone, or None. Only an equal `clone_id` matches."""
    if not isinstance(clone_id, str) or not clone_id:
        return None
    return load(path).get(clone_id)


def _toml_string(text: str) -> str:
    out = ['"']
    for char in text:
        code = ord(char)
        if char in ('"', "\\"):
            out.append("\\" + char)
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04X}")
        elif 0xD800 <= code <= 0xDFFF:
            # A lone surrogate comes from a path that is not valid text. It is for display only.
            out.append("\\uFFFD")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def _toml_list(items: Iterable[str]) -> str:
    return "[" + ", ".join(_toml_string(item) for item in items) + "]"


def _render(entries: dict[str, Authorization]) -> str:
    lines = [
        "# Authorizations of the dream tool. Only 'dream authorize' writes this file.",
        f"version = {POLICY_VERSION}",
    ]
    for clone_id in sorted(entries):
        entry = entries[clone_id]
        lines += [
            "",
            "[[authorization]]",
            f"clone_id = {_toml_string(entry.clone_id)}",
            f"root = {_toml_string(entry.root)}",
            f"providers = {_toml_list(entry.providers)}",
            f"classification = {_toml_string(entry.classification)}",
            f"sources = {_toml_list(entry.sources)}",
            f"date = {_toml_string(entry.date)}",
        ]
    return "\n".join(lines) + "\n"


def _write(entries: dict[str, Authorization], path: Path) -> None:
    """Write the file atomically: a temporary file in the same directory, then os.replace."""
    data = _render(entries).encode("utf-8")
    temporary = ""
    try:
        userdirs.ensure_private(path.parent)
        # mkstemp makes the file for the current user only (mode 0600 on POSIX).
        descriptor, temporary = tempfile.mkstemp(prefix=POLICY_FILE_NAME + ".", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        temporary = ""
    except OSError as exc:
        raise DreamError(f"{POLICY_FILE_NAME}: cannot write the file ({exc.strerror or exc}).") from exc
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _names(values: Iterable[str] | str, what: str) -> tuple[str, ...]:
    if isinstance(values, str):
        values = (values,)
    result = tuple(dict.fromkeys(values))
    if not all(isinstance(item, str) for item in result):
        raise UsageError(f"Each {what} must be a string.")
    return result


def authorize(
    identity: Any,
    providers: Iterable[str] | str,
    classification: str,
    sources: Iterable[str] | str = (),
    *,
    today: datetime.date | None = None,
    path: Path | None = None,
) -> Authorization:
    """Record that the user permits submission for the clone of `identity`. Return the entry.

    `identity` is a `repo_identity.RepoIdentity`. The new entry replaces an entry of the same clone.
    Call this function only for an explicit command of the user.
    """
    clone_id = getattr(identity, "clone_id", None)
    if not isinstance(clone_id, str) or _CLONE_ID.fullmatch(clone_id) is None:
        raise UsageError("Cannot authorize: the repository has no valid clone identifier.")
    provider_names = _names(providers, "provider")
    if not provider_names:
        raise UsageError("Cannot authorize: name one provider or more. The providers are: " + ", ".join(PROVIDERS) + ".")
    for name in provider_names:
        if name not in PROVIDERS:
            raise UsageError(f"Cannot authorize: '{name}' is not a known provider. The providers are: " + ", ".join(PROVIDERS) + ".")
    if classification not in CLASSIFICATIONS:
        raise UsageError("Cannot authorize: the classification must be one of: " + ", ".join(CLASSIFICATIONS) + ".")
    source_names = _names(sources, "source")
    for name in source_names:
        if _SOURCE_NAME.fullmatch(name) is None:
            raise UsageError(f"Cannot authorize: '{name}' is not a valid source name.")
    entry = Authorization(
        clone_id=clone_id,
        root=str(getattr(identity, "root", "")),
        providers=provider_names,
        classification=classification,
        sources=source_names,
        date=(today or datetime.date.today()).isoformat(),
    )
    if path is None:
        path = policy_path()
    entries = load(path)
    entries[clone_id] = entry
    _write(entries, path)
    return entry


def revoke(clone_id: str, *, path: Path | None = None) -> bool:
    """Remove the entry of the clone. Return true if there was an entry.

    Call this function only for an explicit command of the user.
    """
    if path is None:
        path = policy_path()
    entries = load(path)
    if not isinstance(clone_id, str) or clone_id not in entries:
        return False
    del entries[clone_id]
    _write(entries, path)
    return True


def _command(identity: Any, provider: str, source_names: Iterable[str]) -> str:
    parts = ["dream authorize"]
    root = str(getattr(identity, "root", "") or "")
    if root:
        parts.append(f'--repo "{root}"')
    parts.append(f"--provider {provider if provider in PROVIDERS else 'PROVIDER'}")
    parts.append("--classification personal|work|public")
    if SOURCE_TRANSCRIPTS in source_names:
        parts.append("--allow-transcripts")
    return " ".join(parts)


def check(identity: Any, provider: str, source_names: Iterable[str] | str = (), *, path: Path | None = None) -> Authorization:
    """Return the entry when the user permits this submission. If not, raise NotAuthorizedError.

    The submission is permitted only when all of these are true: the policy file has an entry for
    the `clone_id` of `identity`, `provider` is in the entry, and each name in `source_names` is
    in the entry. Call this function before any data leaves the machine.
    """
    wanted = _names(source_names, "source")
    how = f"To authorize, run: {_command(identity, provider, wanted)}"
    clone_id = getattr(identity, "clone_id", None)
    try:
        entry = find(clone_id, path) if isinstance(clone_id, str) else None
    except UsageError as exc:
        raise NotAuthorizedError(str(exc)) from exc
    if entry is None:
        raise NotAuthorizedError(f"This repository is not authorized for cloud submission. No data left the machine. {how}")
    if not isinstance(provider, str) or provider not in entry.providers:
        raise NotAuthorizedError(
            f"This repository is not authorized for the provider '{provider}'. No data left the machine. {how}"
        )
    missing = [name for name in wanted if name not in entry.sources]
    if missing:
        raise NotAuthorizedError(
            "This repository is not authorized to send these sources: "
            + ", ".join(missing)
            + f". No data left the machine. {how}"
        )
    return entry
