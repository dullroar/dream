"""Checks of the model output against the real repository.

``validate_actions`` takes the actions of the consolidate phase and compares
them with the repository on the disk. It returns the actions that passed and
the actions that it rejected, with the reasons.

The model output is data. This module computes the identifier of each action,
the hash of the current file and the diff. It never runs a command that the
model output names. The only process that it starts is ``git ls-files`` with
fixed arguments.

The checks are structural. They do not show that the content of an action is
correct. For that reason each validated action has
``semantic_review_needed: true``. A human must review the meaning.
"""
from __future__ import annotations

import difflib
import fnmatch
import hashlib
import json
import os
import posixpath
import re
import stat
import subprocess
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple
from urllib.parse import unquote

from dream import contracts, engine, pathsafe, phases, prose
from dream.errors import DreamError
from dream.records import Record

VALIDATION_VERSION = 1

SEMANTIC_NOTE = (
    "The checks are structural. They do not show that the content is correct. "
    "A human must review the meaning of each action."
)

ACTION_ID_PREFIX = "A-"
_ACTION_ID_DIGITS = 16

KIND_RECOMMEND = "recommend"
_CHANGE_KINDS = ("add", "modify", "remove", "move")
_NEEDS_TARGET = ("modify", "remove", "move")
_HAS_CONTENT = ("add", "modify")

# ----- the names of the checks in the field ``checked``

CHECK_FORM = "action_form"
CHECK_EVIDENCE = "evidence_ids_known"
CHECK_INSIDE = "path_inside_repository"
CHECK_NO_SYMLINK = "no_symlink_in_path"
CHECK_NOT_GOVERNANCE = "not_governance_file"
CHECK_TARGET_EXISTS = "target_exists"
CHECK_TARGET_ABSENT = "target_absent"
CHECK_TEXT = "text_content"
CHECK_ALLOWED = "allowed_path"
CHECK_PREIMAGE = "preimage_hash"
CHECK_DIFF = "diff_applies"
CHECK_COMMANDS = "command_claims_static"
CHECK_LINKS = "links_checked"

# ----- the codes of the rejections

REJECT_FORM = "bad_form"
REJECT_EVIDENCE = "unknown_evidence_id"
REJECT_PATH = "unsafe_path"
REJECT_MISSING_TARGET = "missing_target"
REJECT_TARGET_EXISTS = "target_exists"
REJECT_NOT_REGULAR = "not_regular_file"
REJECT_TOO_LARGE = "too_large"
REJECT_BINARY = "binary_change"
REJECT_GOVERNANCE = "governance_file"
REJECT_EMPTY = "empty_content"
REJECT_NO_CHANGE = "no_change"
REJECT_PATCH = "patch_does_not_apply"
REJECT_DUPLICATE = "duplicate_action"
REJECT_DEPENDENCY = "dependency_rejected"

# ----- the codes of the warnings

WARN_BROKEN_LINK = "broken_link"
WARN_LINK_OUTSIDE = "link_outside_repository"
WARN_SCRIPT_MISSING = "script_missing"
WARN_SCRIPT_NOT_TRACKED = "script_not_tracked"
WARN_SCRIPT_UNKNOWN = "script_tracking_unknown"
WARN_SCRIPT_UNSAFE = "script_path_unsafe"
WARN_SAME_TARGET = "same_target"
WARN_DEPENDS_ON_RECOMMENDATION = "depends_on_recommendation"

# ----- the states of a command claim

CLAIM_TRACKED = "script_tracked"
CLAIM_MISSING = "script_missing"
CLAIM_NOT_TRACKED = "script_not_tracked"
CLAIM_UNKNOWN = "script_tracking_unknown"
CLAIM_UNSAFE = "script_path_unsafe"
CLAIM_NOT_CHECKED = "not_checked"

# ----- the semantic flags

FLAG_CONFLICT = "conflicts_needing_human"
FLAG_LOW_CONFIDENCE = "low_confidence"
FLAG_HIGH_RISK = "high_risk"
FLAG_HIGH_RISK_OPERATION = "high_risk_operation"
LOW_CONFIDENCE = 0.5

MAX_COMMAND_CLAIMS = 50
_MAX_CLAIM_TEXT = 200

_FORBIDDEN_PATH_CHARS = frozenset(':*?"<>|')

_GOVERNANCE_FILES = frozenset(
    {
        "controls.toml",
        ".pre-commit-config.yaml",
        ".pre-commit-hooks.yaml",
        "lefthook.yml",
        ".lefthook.yml",
    }
)
_HOOK_DIRS_ALWAYS = frozenset({".githooks", ".husky"})
_GIT_HOOK_NAMES = frozenset(
    {
        "applypatch-msg",
        "commit-msg",
        "post-checkout",
        "post-commit",
        "post-merge",
        "post-rewrite",
        "pre-applypatch",
        "pre-commit",
        "pre-merge-commit",
        "pre-push",
        "pre-rebase",
        "prepare-commit-msg",
    }
)
_SCRIPT_SUFFIXES = frozenset(
    {".sh", ".bash", ".zsh", ".py", ".ps1", ".bat", ".cmd", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl"}
)
_DOCUMENT_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".rst", ".adoc", ".org"})
_HOOK_WORD = re.compile(r"(^|[-_.])hooks?($|[-_.])")
_TEST_DIRS = frozenset({"tests", "test", "__tests__", "testing"})
_TEST_NAMES = ("test_*", "*_test.*", "*.test.*", "*.spec.*", "conftest.py")

# Words that start a command line and that are not the script.
_COMMAND_WORDS = frozenset(
    {
        "bash",
        "sh",
        "zsh",
        "python",
        "python3",
        "py",
        "node",
        "pwsh",
        "powershell",
        "ruby",
        "perl",
        "sudo",
        "env",
        "time",
        "uv",
        "npx",
        "source",
        ".",
    }
)
# After one of these options, the next word is code or a module name, not a script path.
_CODE_OPTIONS = frozenset({"-c", "-m", "-e", "-command", "-encodedcommand", "run"})
_SHELL_FENCES = frozenset({"", "sh", "bash", "shell", "zsh", "console", "powershell", "pwsh", "bat", "cmd"})

_FENCE = re.compile(r"^[ \t]*(```+|~~~+)[ \t]*([A-Za-z0-9_+-]*)[^\n]*$")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[[^\]\n]*\]\(\s*(<[^>\n]*>|[^)\s]+)(?:\s+\"[^\"\n]*\"|\s+'[^'\n]*')?\s*\)")
_URL_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_LINE = re.compile(r"[^\n]*\n|[^\n]+")
_NO_NEWLINE = "\\ No newline at end of file\n"

_GIT_LOCATION_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")


class ValidationResult(NamedTuple):
    """The result of ``validate_actions``: the validated and the rejected actions."""

    validated: list[dict[str, Any]]
    rejected: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        """Return the result as JSON data, with the note about the limits of the checks."""
        return {
            "validation_version": VALIDATION_VERSION,
            "note": SEMANTIC_NOTE,
            "validated": list(self.validated),
            "rejected": list(self.rejected),
        }


# ----- small helpers


def _item(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def action_id(operation: str, kind: str, target: str, content: str, new_target: str = "") -> str:
    """Return the stable identifier of an action.

    The identifier is ``A-`` plus the first 16 hexadecimal characters of the
    SHA-256 of the operation, the kind, the target, the new target and the
    content. It does not depend on the run, the machine or the operating system.
    """
    text = json.dumps([operation, kind, target, new_target, content], ensure_ascii=True, separators=(",", ":"))
    return ACTION_ID_PREFIX + hashlib.sha256(text.encode("ascii")).hexdigest()[:_ACTION_ID_DIGITS]


def _lines(text: str) -> list[str]:
    """Split text into lines at ``\\n`` only. Each line keeps its line end."""
    return _LINE.findall(text)


# ----- evidence


def _record_evidence_id(record: Any) -> Any:
    if isinstance(record, Mapping):
        return record.get("evidence_id")
    return getattr(record, "evidence_id", None)


def _chunk_evidence_ids(data: Any) -> set[str]:
    """Return the evidence identifiers in the data of ``chunks.json``."""
    found: set[str] = set()
    chunks = data.get("chunks") if isinstance(data, Mapping) else data
    for chunk in chunks if isinstance(chunks, list) else ():
        records = chunk.get("records") if isinstance(chunk, Mapping) else None
        for prepared in records if isinstance(records, list) else ():
            if not isinstance(prepared, Mapping):
                continue
            others = prepared.get("also_seen_in")
            values = [_record_evidence_id(prepared.get("record")), prepared.get("part_of")]
            values.extend(others if isinstance(others, list) else [])
            found.update(value for value in values if isinstance(value, str) and value)
    return found


def known_evidence_ids(run: Any, snapshot: Any) -> frozenset[str]:
    """Return the evidence identifiers that an action of the run can name.

    These are the identifiers of the records of the snapshot, and the
    identifiers in ``chunks.json`` of the run (a split record has one
    identifier for each part). ``run`` and ``snapshot`` can be ``None``.
    """
    found: set[str] = set()
    if isinstance(snapshot, Mapping):
        records = snapshot.get("records")
    else:
        records = getattr(snapshot, "records", None)
    if isinstance(records, (list, tuple)):
        for record in records:
            value = _record_evidence_id(record)
            if isinstance(value, str) and value:
                found.add(value)
    if run is not None and run.has_artifact(engine.CHUNKS):
        found.update(_chunk_evidence_ids(run.read_artifact(engine.CHUNKS)))
    return frozenset(found)


# ----- paths


def _safe_relative(real_root: str, text: str) -> tuple[str, str]:
    """Check a path of the model. Return the normal form (with ``/``) and the real path.

    Raise ``DreamError`` when the path fails ``pathsafe.resolve_inside``, has
    a symlink in it, is in the Git directory or has a character that is not
    safe on all systems.
    """
    if any(ord(char) < 32 or ord(char) == 127 or char in _FORBIDDEN_PATH_CHARS for char in text):
        raise DreamError("The path has a character that is not permitted.")
    resolved = str(pathsafe.resolve_inside(real_root, text))
    lexical = os.path.normpath(os.path.join(real_root, text))
    if os.path.normcase(resolved) != os.path.normcase(lexical):
        raise DreamError(f"The path has a symlink in it: {text}")
    relative = Path(os.path.relpath(resolved, real_root)).as_posix()
    parts = relative.split("/")
    if relative == "." or parts[0] == "..":
        raise DreamError(f"The path is not a file in the repository: {text}")
    if any(part.casefold() == ".git" for part in parts):
        raise DreamError(f"The path is in the Git directory: {text}")
    return relative, resolved


def _suffix(name: str) -> str:
    return posixpath.splitext(name)[1]


def governance_reason(relative: str) -> str | None:
    """Return why a path is a governance file, or ``None``.

    Governance files are ``controls.toml``, the workflows in
    ``.github/workflows``, hook scripts and test files. The comparison
    ignores case.
    """
    parts = relative.casefold().split("/")
    name = parts[-1]
    suffix = _suffix(name)
    if name in _GOVERNANCE_FILES:
        return "a control file"
    if parts[:2] == [".github", "workflows"] and len(parts) > 2:
        return "a CI workflow"
    is_script = suffix in _SCRIPT_SUFFIXES or suffix == ""
    if any(part in _HOOK_DIRS_ALWAYS for part in parts[:-1]):
        return "a hook script"
    if is_script and ("hooks" in parts[:-1] or name in _GIT_HOOK_NAMES or _HOOK_WORD.search(name)):
        return "a hook script"
    if any(part in _TEST_DIRS for part in parts[:-1]):
        return "a test file"
    if suffix not in _DOCUMENT_SUFFIXES and any(fnmatch.fnmatchcase(name, pattern) for pattern in _TEST_NAMES):
        return "a test file"
    return None


def _clean_pattern(text: str) -> str:
    parts = [part for part in text.replace("\\", "/").split("/") if part not in ("", ".")]
    return "/".join(parts)


def allowed_patterns(config: Any) -> tuple[str, ...]:
    """Return the path patterns in which the tool can apply a change.

    The memory directory of the configuration is always in the result. The
    patterns of ``[apply] allowed_paths`` follow, when the configuration has
    that key. A pattern with ``..`` is ignored.
    """
    memory = getattr(getattr(config, "repository", None), "memory_directory", None)
    wanted: list[Any] = [memory if isinstance(memory, str) and memory else "memory"]
    extra = getattr(getattr(config, "apply", None), "allowed_paths", None)
    if isinstance(extra, (list, tuple)):
        wanted.extend(extra)
    result: list[str] = []
    for value in wanted:
        if not isinstance(value, str):
            continue
        pattern = _clean_pattern(value)
        if pattern and ".." not in pattern.split("/") and pattern not in result:
            result.append(pattern)
    return tuple(result)


def _match_parts(pattern: list[str], path: list[str]) -> bool:
    if not pattern:
        # The pattern names the path or a directory above it.
        return True
    if pattern[0] == "**":
        return any(_match_parts(pattern[1:], path[skip:]) for skip in range(len(path) + 1))
    if not path or not fnmatch.fnmatchcase(path[0], pattern[0]):
        return False
    return _match_parts(pattern[1:], path[1:])


def is_allowed_path(relative: str, patterns: Iterable[str]) -> bool:
    """Return true when a path agrees with one of the allowed patterns.

    ``*`` and ``?`` match in one part of the path. ``**`` matches any number
    of parts. A pattern that names a directory allows all files below it. The
    comparison does not ignore case.
    """
    path = relative.split("/")
    return any(_match_parts(pattern.split("/"), path) for pattern in patterns)


def _read_current(path: str) -> tuple[bytes, str, str]:
    """Read the current target. Return the bytes, the text and the Git file mode.

    Raise ``_Reject`` when the path is not a regular text file in the size limit.
    """
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode):
            raise _Reject(REJECT_NOT_REGULAR, "The target is not a regular file.")
        if info.st_size > pathsafe.DEFAULT_LIMIT_BYTES:
            raise _Reject(REJECT_TOO_LARGE, "The target file is larger than the size limit.")
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise _Reject(REJECT_NOT_REGULAR, f"The tool cannot read the target: {exc.strerror or exc}") from exc
    if b"\x00" in data:
        raise _Reject(REJECT_BINARY, "The target file is binary.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _Reject(REJECT_BINARY, "The target file is not UTF-8 text.") from None
    executable = os.name != "nt" and bool(info.st_mode & 0o111)
    return data, text, "100755" if executable else "100644"


class _Reject(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ----- diff


def _label(prefix: str, relative: str) -> str:
    # A tab after a name with a space shows where the name ends.
    return prefix + relative + ("\t" if " " in relative else "")


def _hunks(old: str, new: str) -> str:
    """Return the hunks of a unified diff from ``old`` to ``new``, without the file header."""
    output: list[str] = []
    lines = difflib.unified_diff(_lines(old), _lines(new), "a", "b", n=3, lineterm="\n")
    for number, line in enumerate(lines):
        if number < 2:
            continue
        if line.endswith("\n"):
            output.append(line)
        else:
            output.append(line + "\n" + _NO_NEWLINE)
    return "".join(output)


def build_diff(kind: str, target: str, old: str, new: str, new_target: str = "", mode: str = "100644") -> str:
    """Return a diff in the Git form for one action.

    ``kind`` is ``add``, ``modify``, ``remove`` or ``move``. ``old`` is the
    current text (empty for ``add``). ``new`` is the new text (empty for
    ``remove``). A ``move`` gives a rename with no change of content.
    """
    if kind == "move":
        return (
            f"diff --git a/{target} b/{new_target}\n"
            "similarity index 100%\n"
            f"rename from {target}\n"
            f"rename to {new_target}\n"
        )
    head = f"diff --git a/{target} b/{target}\n"
    old_label, new_label = _label("a/", target), _label("b/", target)
    if kind == "add":
        head += "new file mode 100644\n"
        old_label, old = "/dev/null", ""
    elif kind == "remove":
        head += f"deleted file mode {mode}\n"
        new_label, new = "/dev/null", ""
    body = _hunks(old, new)
    if not body:
        return head
    return f"{head}--- {old_label}\n+++ {new_label}\n{body}"


def apply_diff(old: str, diff: str) -> str:
    """Apply the hunks of a unified diff to ``old``. Return the new text.

    The function is strict: each context line and each removed line must be
    equal to the line of ``old`` at that position. If not, it raises
    ``DreamError``. It ignores the lines of the file header.
    """
    source = _lines(old)
    patch = _lines(diff)
    output: list[str] = []
    position = 0
    index = 0
    while index < len(patch):
        match = _HUNK.match(patch[index])
        index += 1
        if not match:
            continue
        start = int(match.group(1))
        old_count = int(match.group(2)) if match.group(2) is not None else 1
        new_count = int(match.group(4)) if match.group(4) is not None else 1
        first = start - 1 if old_count else start
        if first < position or first > len(source):
            raise DreamError("The diff does not apply: a hunk starts at a wrong line.")
        output.extend(source[position:first])
        position = first
        while old_count > 0 or new_count > 0:
            if index >= len(patch):
                raise DreamError("The diff does not apply: a hunk is not complete.")
            line = patch[index]
            index += 1
            sign, payload = line[:1], line[1:]
            if index < len(patch) and patch[index].startswith("\\"):
                payload = payload[:-1] if payload.endswith("\n") else payload
                index += 1
            if sign in (" ", "-"):
                if position >= len(source) or source[position] != payload:
                    raise DreamError(f"The diff does not apply: line {position + 1} is different.")
                position += 1
                old_count -= 1
                if sign == " ":
                    output.append(payload)
                    new_count -= 1
            elif sign == "+":
                output.append(payload)
                new_count -= 1
            else:
                raise DreamError("The diff does not apply: a hunk has a line with no sign.")
        if old_count < 0 or new_count < 0:
            raise DreamError("The diff does not apply: a hunk has too many lines.")
    output.extend(source[position:])
    return "".join(output)


# ----- command claims (static checks only)


class _TrackedFiles:
    """The files that Git tracks in the repository. The list is read one time, when necessary."""

    def __init__(self, real_root: str):
        self._root = real_root
        self._loaded = False
        self._files: frozenset[str] | None = None

    def contains(self, relative: str) -> bool | None:
        """Return true or false, or ``None`` when Git cannot give the list."""
        if not self._loaded:
            self._files = self._load()
            self._loaded = True
        return None if self._files is None else relative in self._files

    def _load(self) -> frozenset[str] | None:
        env = dict(os.environ)
        for name in _GIT_LOCATION_VARIABLES:
            env.pop(name, None)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        try:
            # The arguments are fixed. No text of the model output goes to a process.
            done = subprocess.run(
                ["git", "ls-files", "-z"],
                cwd=self._root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except OSError:
            return None
        if done.returncode != 0:
            return None
        names = done.stdout.decode("utf-8", "surrogateescape").split("\x00")
        return frozenset(name for name in names if name)


def _command_candidates(text: str) -> list[tuple[str, bool]]:
    """Return the possible commands in Markdown text: ``(text, from_shell_block)``."""
    found: list[tuple[str, bool]] = []
    prose: list[str] = []
    fence = ""
    is_shell = False
    for line in text.split("\n"):
        match = _FENCE.match(line)
        if match and not fence:
            fence = match.group(1)[0] * 3
            is_shell = match.group(2).lower() in _SHELL_FENCES
            continue
        if fence:
            if match and match.group(1).startswith(fence):
                fence = ""
                continue
            if is_shell:
                command = line.strip()
                for prompt in ("$ ", "> ", "PS> "):
                    command = command.removeprefix(prompt)
                if command and not command.startswith("#"):
                    found.append((command, True))
            continue
        prose.append(line)
    for match in _INLINE_CODE.finditer("\n".join(prose)):
        found.append((match.group(1).strip(), False))
    return found


def _script_word(command: str, from_block: bool) -> tuple[bool, str | None]:
    """Return ``(is_command, script)`` for one candidate. ``script`` can be ``None``."""
    words = [word.strip("\"'") for word in command.split()]
    words = [word for word in words if word]
    saw_command_word = False
    while words and (_ENV_ASSIGNMENT.match(words[0]) or words[0].lower() in _COMMAND_WORDS):
        saw_command_word = saw_command_word or words[0].lower() in _COMMAND_WORDS
        words.pop(0)
    for word in words:
        if word.lower() in _CODE_OPTIONS:
            return saw_command_word or from_block, None
        if word.startswith("-"):
            continue
        has_script_suffix = _suffix(word.lower()) in _SCRIPT_SUFFIXES
        if has_script_suffix or word.startswith("./") or (saw_command_word and ("/" in word or "\\" in word)):
            return True, word
        break
    return saw_command_word or from_block, None


def _command_claims(texts: Iterable[str], real_root: str, tracked: _TrackedFiles) -> tuple[list[dict], list[dict]]:
    """Check the commands that the texts name, with static checks. Run nothing."""
    claims: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    seen: set[str] = set()
    for text in texts:
        for command, from_block in _command_candidates(text):
            if command in seen or len(claims) >= MAX_COMMAND_CLAIMS:
                continue
            is_command, word = _script_word(command, from_block)
            if not is_command:
                continue
            seen.add(command)
            shown = command[:_MAX_CLAIM_TEXT]
            if word is None:
                claims.append({"command": shown, "script": None, "status": CLAIM_NOT_CHECKED})
                continue
            try:
                relative, resolved = _safe_relative(real_root, word)
            except DreamError:
                claims.append({"command": shown, "script": word[:_MAX_CLAIM_TEXT], "status": CLAIM_UNSAFE})
                warnings.append(_item(WARN_SCRIPT_UNSAFE, f"The script path of a command is not safe: {shown}"))
                continue
            if not os.path.isfile(resolved):
                status, code, problem = CLAIM_MISSING, WARN_SCRIPT_MISSING, "does not exist"
            else:
                is_tracked = tracked.contains(relative)
                if is_tracked:
                    status, code, problem = CLAIM_TRACKED, "", ""
                elif is_tracked is None:
                    status, code, problem = CLAIM_UNKNOWN, WARN_SCRIPT_UNKNOWN, "has an unknown Git state"
                else:
                    status, code, problem = CLAIM_NOT_TRACKED, WARN_SCRIPT_NOT_TRACKED, "is not tracked by Git"
            claims.append({"command": shown, "script": relative, "status": status})
            if code:
                warnings.append(_item(code, f"The script {relative} {problem}. The tool did not run it."))
    return claims, warnings


# ----- links


def _without_code_blocks(text: str) -> str:
    kept: list[str] = []
    fence = ""
    for line in text.split("\n"):
        match = _FENCE.match(line)
        if match and not fence:
            fence = match.group(1)[0] * 3
        elif fence:
            if match and match.group(1).startswith(fence):
                fence = ""
        else:
            kept.append(line)
    return _INLINE_CODE.sub("", "\n".join(kept))


def _link_warnings(content: str, target: str, real_root: str, planned: frozenset[str]) -> list[dict[str, str]]:
    """Return a warning for each relative Markdown link to a file that does not exist."""
    warnings: list[dict[str, str]] = []
    seen: set[str] = set()
    base = posixpath.dirname(target)
    for match in _LINK.finditer(_without_code_blocks(content)):
        link = match.group(1).strip("<>").strip()
        if not link or link in seen:
            continue
        seen.add(link)
        if link.startswith(("#", "//")) or _URL_SCHEME.match(link):
            continue
        path = unquote(link.split("#", 1)[0].split("?", 1)[0])
        if not path or "\x00" in path:
            continue
        if path.startswith("/"):
            candidate = posixpath.normpath(path.lstrip("/") or ".")
        else:
            candidate = posixpath.normpath(posixpath.join(base, path))
        if candidate == ".." or candidate.startswith("../"):
            warnings.append(_item(WARN_LINK_OUTSIDE, f"The link {link} points outside the repository."))
            continue
        if candidate in planned or os.path.exists(os.path.join(real_root, *candidate.split("/"))):
            continue
        warnings.append(_item(WARN_BROKEN_LINK, f"The link {link} points to a file that does not exist: {candidate}"))
    return warnings


# ----- one action


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _form_problems(action: Any, index: int, count: int) -> list[str]:
    """Return the problems in the form of one action. The list is empty for a correct form."""
    if not isinstance(action, Mapping):
        return ["the action is not an object"]
    problems: list[str] = []
    if action.get("operation") not in contracts.OPERATIONS:
        problems.append("operation: is not one of the operations")
    if action.get("kind") not in contracts.ACTION_KINDS:
        problems.append("kind: is not one of the kinds")
    for name in ("target", "new_target", "content", "rationale"):
        if not isinstance(action.get(name), str):
            problems.append(f"{name}: is not text")
    if not action.get("target"):
        problems.append("target: is empty")
    for name in ("evidence_ids", "conflicts_needing_human"):
        value = action.get(name)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            problems.append(f"{name}: is not a list of text")
    if action.get("risk") not in contracts.RISKS:
        problems.append("risk: is not one of the risks")
    confidence = action.get("confidence")
    if not _is_number(confidence) or not 0 <= confidence <= 1:
        problems.append("confidence: is not a number from 0 to 1")
    depends = action.get("depends_on")
    if not isinstance(depends, list) or not all(isinstance(item, int) and not isinstance(item, bool) for item in depends):
        problems.append("depends_on: is not a list of integers")
    elif any(item < 0 or item >= count or item == index for item in depends):
        problems.append("depends_on: names an action that does not exist, or the action itself")
    if not problems:
        kind = action["kind"]
        if kind == "move" and not action["new_target"]:
            problems.append("new_target: is required for the kind 'move'")
        if kind != "move" and action["new_target"]:
            problems.append(f"new_target: must be empty for the kind {kind!r}")
    return problems


class _Context(NamedTuple):
    real_root: str
    known: frozenset[str]
    patterns: tuple[str, ...]
    high_risk_operations: frozenset[str]
    tracked: _TrackedFiles
    documents: dict[int, dict[str, Record]] | None


def document_problem(
    action: Mapping[str, Any], document: str, old: str, patterns: tuple[str, ...], source: Record | None,
) -> str:
    """Check a document at validation and again before any write."""
    if document not in patterns[1:]:
        return "The user configuration does not name this exact document."
    if action["kind"] != "modify" or action["operation"] not in prose.EDIT_OPERATIONS:
        return "Only corrections to existing documents can be applied."
    if not source or source.content != old or source.evidence_id not in action["evidence_ids"]:
        return "The request lacks a complete, current, cited copy of this document."
    if action["conflicts_needing_human"]:
        return "Resolve the conflict before changing the document."
    return ""


def _semantic_flags(action: Mapping[str, Any], context: _Context) -> list[str]:
    flags: list[str] = []
    if action["conflicts_needing_human"]:
        flags.append(FLAG_CONFLICT)
    if action["confidence"] < LOW_CONFIDENCE:
        flags.append(FLAG_LOW_CONFIDENCE)
    if action["risk"] == "high" or action["target"] == "AGENTS.md":
        flags.append(FLAG_HIGH_RISK)
    if action["operation"] in context.high_risk_operations:
        flags.append(FLAG_HIGH_RISK_OPERATION)
    return flags


def _check_action(action: Any, index: int, count: int, context: _Context) -> tuple[dict | None, list[dict]]:
    """Check one action. Return ``(validated, [])`` or ``(None, reasons)``."""
    problems = _form_problems(action, index, count)
    if problems:
        return None, [_item(REJECT_FORM, problem) for problem in problems]

    reasons: list[dict[str, str]] = []
    proposed = action["kind"]
    content = action["content"] if proposed in _HAS_CONTENT or proposed == KIND_RECOMMEND else ""

    evidence = list(action["evidence_ids"])
    unknown = [value for value in evidence if value not in context.known]
    if not evidence:
        reasons.append(_item(REJECT_EVIDENCE, "The action has no evidence identifier."))
    elif unknown:
        reasons.append(_item(REJECT_EVIDENCE, "The snapshot does not have the evidence: " + ", ".join(unknown[:10])))

    target = new_target = path = new_path = ""
    try:
        target, path = _safe_relative(context.real_root, action["target"])
        if proposed == "move":
            new_target, new_path = _safe_relative(context.real_root, action["new_target"])
    except DreamError as exc:
        reasons.append(_item(REJECT_PATH, str(exc)))
        return None, reasons

    if "\x00" in content:
        reasons.append(_item(REJECT_BINARY, "The new content has a NUL character. The file would be binary."))
    else:
        try:
            content.encode("utf-8")
        except UnicodeEncodeError:
            reasons.append(_item(REJECT_BINARY, "The new content is not text that UTF-8 can encode."))

    old_bytes: bytes | None = None
    old_text = ""
    mode = "100644"
    if proposed in _CHANGE_KINDS:
        for relative in filter(None, (target, new_target)):
            why = governance_reason(relative)
            if why:
                reasons.append(_item(REJECT_GOVERNANCE, f"{relative} is {why}. The tool does not change it."))
        exists = os.path.lexists(path)
        if proposed == "add":
            if exists:
                reasons.append(_item(REJECT_TARGET_EXISTS, f"The target exists already: {target}"))
        elif not exists:
            reasons.append(_item(REJECT_MISSING_TARGET, f"The target does not exist: {target}"))
        else:
            try:
                old_bytes, old_text, mode = _read_current(path)
            except _Reject as exc:
                reasons.append(_item(exc.code, f"{exc.message} ({target})"))
        if proposed == "move" and os.path.lexists(new_path):
            reasons.append(_item(REJECT_TARGET_EXISTS, f"The new target exists already: {new_target}"))
        if proposed in _HAS_CONTENT and not content:
            reasons.append(_item(REJECT_EMPTY, f"The kind {proposed!r} needs content."))
        if proposed == "modify" and old_bytes is not None and old_text == content:
            reasons.append(_item(REJECT_NO_CHANGE, "The new content is the same as the current content."))
    if reasons:
        return None, reasons

    checked = [CHECK_FORM, CHECK_EVIDENCE, CHECK_INSIDE, CHECK_NO_SYMLINK]
    kind = proposed
    recommendation_reason = ""
    diff = ""
    preimage: str | None = None
    if proposed in _CHANGE_KINDS:
        checked.append(CHECK_NOT_GOVERNANCE)
        checked.append(CHECK_TARGET_ABSENT if proposed == "add" else CHECK_TARGET_EXISTS)
        checked.append(CHECK_TEXT)
        outside = [
            item for item in (target, new_target) if item and (
                not is_allowed_path(item, context.patterns) or not prose.eligible(item, context.patterns[0])
            )
        ]
        document = next((p for p in (target, new_target) if prose.document(p)), "")
        problem = ""
        if mode == "100755" or prose.protected_text(old_text, content):
            problem = "Executable text, generated indexes and shared rules are protected."
        elif document and context.documents is not None:
            source = context.documents.get(index, {}).get(document)
            problem = document_problem(action, document, old_text, context.patterns, source)
        if outside:
            kind = KIND_RECOMMEND
            recommendation_reason = (
                "The path is not in the allowed paths: " + ", ".join(outside) + ". The tool does not apply this change."
            )
        elif problem:
            kind = KIND_RECOMMEND
            recommendation_reason = problem
        else:
            checked.append(CHECK_ALLOWED)
    if kind != KIND_RECOMMEND:
        diff = build_diff(kind, target, old_text, content, new_target, mode)
        expected = old_text if kind == "move" else content
        try:
            applied = apply_diff(old_text, diff)
        except DreamError as exc:
            return None, [_item(REJECT_PATCH, str(exc))]
        if applied != expected:
            return None, [_item(REJECT_PATCH, "The diff does not give the new content.")]
        if old_bytes is not None:
            preimage = _sha256_bytes(old_bytes)
        checked.extend([CHECK_PREIMAGE, CHECK_DIFF])

    claims, warnings = _command_claims((content, action["rationale"]), context.real_root, context.tracked)
    checked.append(CHECK_COMMANDS)

    validated = {
        "index": index,
        "action_id": action_id(action["operation"], kind, target, content, new_target),
        "operation": action["operation"],
        "kind": kind,
        "proposed_kind": proposed,
        "applicable": kind != KIND_RECOMMEND,
        "recommendation_reason": recommendation_reason,
        "target": target,
        "new_target": new_target,
        "content": content,
        "rationale": action["rationale"],
        "evidence_ids": evidence,
        "risk": "high" if target == "AGENTS.md" else action["risk"],
        "confidence": action["confidence"],
        "depends_on": list(action["depends_on"]),
        "depends_on_ids": [],
        "conflicts_needing_human": list(action["conflicts_needing_human"]),
        "preimage_sha256": preimage,
        "diff": diff,
        "checked": checked,
        "warnings": warnings,
        "command_claims": claims,
        "semantic_review_needed": True,
        "semantic_flags": _semantic_flags(action, context),
    }
    return validated, []


# ----- all actions


def _rejected(index: int, action: Any, reasons: list[dict[str, str]]) -> dict[str, Any]:
    return {"index": index, "action": action, "reasons": reasons}


def _real_root(identity: Any) -> str:
    root = getattr(identity, "root", identity)
    if not isinstance(root, (str, os.PathLike)):
        raise DreamError("The identity of the repository has no root directory.")
    real_root = os.path.realpath(os.fspath(root))
    if not os.path.isdir(real_root):
        raise DreamError(f"The root of the repository is not a directory: {root}")
    return real_root


def validate_actions(run: Any, actions: Any, snapshot: Any, identity: Any, config: Any) -> ValidationResult:
    """Check the actions of the model against the repository.

    ``run`` is the run (``engine.Run``) or ``None``. ``actions`` is the list
    of actions of the consolidate phase, or the object with the key
    ``actions``. ``snapshot`` is the snapshot of the run. ``identity`` is the
    ``RepoIdentity`` of the repository. ``config`` is the configuration.

    Return ``ValidationResult(validated, rejected)``. A validated action has
    the fields of the action and the values that the tool computed:
    ``action_id``, ``preimage_sha256``, ``diff``, ``checked``, ``warnings``,
    ``command_claims`` and ``semantic_review_needed``. An action for a path
    outside the allowed paths gets the kind ``recommend``; the tool never
    applies it. A rejected entry has ``index``, ``action`` and ``reasons``.

    The function changes no file and runs no command of the model output.
    Bad model output never raises. ``DreamError`` shows a problem with the
    arguments or with the artifacts of the run.
    """
    items = actions.get("actions") if isinstance(actions, Mapping) else actions
    if not isinstance(items, (list, tuple)):
        raise DreamError("The actions to validate are not a list.")
    real_root = _real_root(identity)
    high_risk = getattr(getattr(config, "escalation", None), "high_risk_actions", ())
    patterns = allowed_patterns(config)
    documents = None
    # Standalone path/diff checks have no provider request. Both transports
    # validate with a run, and apply always requires the saved request.
    if run is not None and any(prose.document(p) for p in patterns):
        documents = phases.document_inputs(run)
    context = _Context(
        real_root=real_root,
        known=known_evidence_ids(run, snapshot),
        patterns=patterns,
        high_risk_operations=frozenset(item for item in high_risk if isinstance(item, str)),
        tracked=_TrackedFiles(real_root),
        documents=documents,
    )

    passed: dict[int, dict[str, Any]] = {}
    failed: dict[int, dict[str, Any]] = {}
    seen_ids: dict[str, int] = {}
    for index, action in enumerate(items):
        validated, reasons = _check_action(action, index, len(items), context)
        if validated is not None and validated["action_id"] in seen_ids:
            first = seen_ids[validated["action_id"]]
            validated, reasons = None, [_item(REJECT_DUPLICATE, f"The action is the same as the action {first}.")]
        if validated is None:
            failed[index] = _rejected(index, action, reasons)
        else:
            seen_ids[validated["action_id"]] = index
            passed[index] = validated

    # An action cannot stay when an action that it depends on is rejected.
    changed = True
    while changed:
        changed = False
        for index in sorted(passed):
            bad = [other for other in passed[index]["depends_on"] if other in failed]
            if bad:
                reason = _item(REJECT_DEPENDENCY, "The action depends on a rejected action: " + ", ".join(map(str, bad)))
                failed[index] = _rejected(index, items[index], [reason])
                del passed[index]
                changed = True

    planned = frozenset(
        item["new_target"] if item["proposed_kind"] == "move" else item["target"]
        for item in passed.values()
        if item["proposed_kind"] in ("add", "move")
    )
    by_target: dict[str, list[int]] = {}
    for index, item in passed.items():
        if item["applicable"]:
            for name in filter(None, (item["target"], item["new_target"])):
                by_target.setdefault(name, []).append(index)
    for index, item in passed.items():
        item["depends_on_ids"] = [passed[other]["action_id"] for other in item["depends_on"]]
        if item["applicable"] and any(not passed[other]["applicable"] for other in item["depends_on"]):
            item["warnings"].append(
                _item(WARN_DEPENDS_ON_RECOMMENDATION, "The action depends on a recommendation that the tool does not apply.")
            )
        if item["applicable"]:
            others = sorted({o for name in (item["target"], item["new_target"]) for o in by_target.get(name, [])} - {index})
            if others:
                text = ", ".join(map(str, others))
                item["warnings"].append(_item(WARN_SAME_TARGET, f"Other actions change the same path: {text}"))
        if item["content"]:
            item["warnings"].extend(_link_warnings(item["content"], item["target"], real_root, planned))
            item["checked"].append(CHECK_LINKS)

    return ValidationResult(
        validated=[passed[index] for index in sorted(passed)],
        rejected=[failed[index] for index in sorted(failed)],
    )
