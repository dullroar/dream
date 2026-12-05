"""The prompts and the output schemas of the model phases, with versions.

There are three phases: ``extract``, ``consolidate`` and ``critique``. Each
phase has one prompt in ``prompts/<phase>.md`` and one output schema in
``schemas/``. The first line of a prompt file is ``version: N``.

The schemas go to the providers as structured-output schemas. For that reason
they use only a small set of keywords (see ``SUPPORTED_SCHEMA_KEYWORDS``):
every property is required, each object refuses other properties, and there
is no length limit and no number limit. The extra limits are in the table
``LIMITS``. ``parse_output`` checks them after the schema check.

The model output is data. This module checks its form only. It does not
check that a path exists or that an evidence identifier is known; the
validation of a run does that.
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from dream import schema_check
from dream.errors import DreamError

PHASES = ("extract", "consolidate", "critique")

OPERATIONS = (
    "remember",
    "forget",
    "consolidate",
    "reconcile",
    "promote",
    "demote",
    "generalize",
    "automate",
    "encapsulate",
    "synchronize",
    "optimize",
    "critique",
)

ACTION_KINDS = ("add", "modify", "remove", "move", "recommend")
RISKS = ("low", "medium", "high")
ISSUES = ("unsupported_claim", "loss_of_meaning", "unsafe", "excess_context")

# The only keywords that a schema for a provider can use.
SUPPORTED_SCHEMA_KEYWORDS = frozenset(
    {"type", "properties", "required", "additionalProperties", "items", "enum", "const"}
)

# The delimiter lines around one piece of evidence in a request. The prompts
# describe these lines. The request builder writes them with ``str.format``.
EVIDENCE_BEGIN = "<<<EVIDENCE {evidence_id}>>>"
EVIDENCE_END = "<<<END EVIDENCE {evidence_id}>>>"

_PACKAGE_DIR = Path(__file__).parent
_PROMPT_DIR = _PACKAGE_DIR / "prompts"
_SCHEMA_DIR = _PACKAGE_DIR / "schemas"
_SCHEMA_FILES = {
    "extract": "candidates.schema.json",
    "consolidate": "actions.schema.json",
    "critique": "critique.schema.json",
}
_VERSION_KEY = "version:"

_EVIDENCE_ID = {"pattern": "^E-[0-9a-f]{16}$"}
_EVIDENCE_IDS = {"minItems": 1, "maxItems": 50}
_CONFIDENCE = {"minimum": 0, "maximum": 1}

# The extra limits: text lengths, list sizes and value ranges. A key is the
# location of a value in the output. ``name[]`` is each item of the list
# ``name``. A value is a set of rules in the words of ``dream.schema_check``.
LIMITS: dict[str, dict[str, dict[str, Any]]] = {
    "extract": {
        "observations": {"maxItems": 200},
        "observations[].statement": {"minLength": 1, "maxLength": 2000},
        "observations[].evidence_ids": _EVIDENCE_IDS,
        "observations[].evidence_ids[]": _EVIDENCE_ID,
        "observations[].confidence": _CONFIDENCE,
        "observations[].uncertainty": {"maxLength": 2000},
    },
    "consolidate": {
        "actions": {"maxItems": 100},
        "actions[].target": {"minLength": 1, "maxLength": 1024},
        "actions[].new_target": {"maxLength": 1024},
        "actions[].content": {"maxLength": 200000},
        "actions[].rationale": {"minLength": 1, "maxLength": 4000},
        "actions[].evidence_ids": _EVIDENCE_IDS,
        "actions[].evidence_ids[]": _EVIDENCE_ID,
        "actions[].confidence": _CONFIDENCE,
        "actions[].depends_on": {"maxItems": 50},
        "actions[].depends_on[]": {"minimum": 0},
        "actions[].conflicts_needing_human": {"maxItems": 20},
        "actions[].conflicts_needing_human[]": {"minLength": 1, "maxLength": 2000},
    },
    "critique": {
        "findings": {"maxItems": 200},
        "findings[].action_index": {"minimum": 0},
        "findings[].explanation": {"minLength": 1, "maxLength": 4000},
    },
}


@dataclass(frozen=True)
class Prompt:
    """The prompt of one phase. ``text`` does not contain the version line."""

    phase: str
    version: int
    text: str


def _check_phase(phase: str) -> None:
    if phase not in PHASES:
        raise ValueError(f"unknown phase {phase!r}; the phases are {', '.join(PHASES)}")


def _read_text(path: Path) -> str:
    """Read a package file. The result has the same line ends on all systems."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DreamError(f"cannot read the contract file {path.name}: {exc}") from exc
    return text.replace("\r\n", "\n").replace("\r", "\n")


@lru_cache(maxsize=None)
def load_prompt(phase: str) -> Prompt:
    """Return the prompt of a phase and its version.

    Raise ``ValueError`` for an unknown phase. Raise ``DreamError`` if the
    file is missing or its first line is not ``version: N``.
    """
    _check_phase(phase)
    path = _PROMPT_DIR / f"{phase}.md"
    first, _, rest = _read_text(path).partition("\n")
    number = first[len(_VERSION_KEY):].strip() if first.startswith(_VERSION_KEY) else ""
    if not (number.isascii() and number.isdigit()) or int(number) < 1:
        raise DreamError(f"the first line of the prompt {path.name} must be 'version: N'")
    text = rest.strip()
    if not text:
        raise DreamError(f"the prompt {path.name} is empty")
    return Prompt(phase, int(number), text + "\n")


def prompt_version(phase: str) -> int:
    """Return the version number of the prompt of a phase."""
    return load_prompt(phase).version


@lru_cache(maxsize=None)
def _schema(phase: str) -> dict:
    _check_phase(phase)
    path = _SCHEMA_DIR / _SCHEMA_FILES[phase]
    try:
        schema = json.loads(_read_text(path))
        schema_check.check_schema(schema)
    except ValueError as exc:
        raise DreamError(f"the schema {path.name} is not correct: {exc}") from exc
    return schema


def load_schema(phase: str) -> dict:
    """Return the output schema of a phase, as it goes to a provider.

    The result is a copy. A caller can change it.
    """
    return copy.deepcopy(_schema(phase))


def _sub_schema(schema: dict, location: str) -> dict:
    """Return the part of a schema for a location such as ``actions[].target``."""
    node = schema
    for part in location.split("."):
        name = part.removesuffix("[]")
        node = node["properties"][name]
        if part.endswith("[]"):
            node = node["items"]
    return node


@lru_cache(maxsize=None)
def _limit_schema(phase: str) -> dict:
    """Return the schema of a phase together with the rules of ``LIMITS``."""
    schema = load_schema(phase)
    for location, rules in LIMITS[phase].items():
        _sub_schema(schema, location).update(rules)
    schema_check.check_schema(schema)
    return schema


@lru_cache(maxsize=None)
def contract_version() -> str:
    """Return a hash of all prompts, all schemas and the limits.

    The value changes when a prompt, a schema or a limit changes. It does not
    depend on the operating system or on the line ends of the files.
    """
    parts: list[Any] = []
    for phase in PHASES:
        prompt = load_prompt(phase)
        parts.append([phase, prompt.version, prompt.text, _schema(phase), LIMITS[phase]])
    text = json.dumps(parts, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _bad_constant(name: str) -> Any:
    raise ValueError(f"the value {name} is not JSON")


def _with_schema_spelling(data: Any, schema: dict) -> Any:
    """Return the data with each enum value in the spelling of the schema.

    A provider can return an enum value with a different capital letter. The
    function compares without case. A value that agrees with no enum value
    stays as it is, and the schema check reports it.
    """
    if isinstance(data, str):
        choices = [item for item in schema.get("enum", []) if isinstance(item, str)]
        if choices and data not in choices:
            found = [item for item in choices if item.casefold() == data.casefold()]
            if len(found) == 1:
                return found[0]
        return data
    if isinstance(data, list) and "items" in schema:
        return [_with_schema_spelling(item, schema["items"]) for item in data]
    if isinstance(data, dict):
        properties = schema.get("properties", {})
        return {
            name: _with_schema_spelling(value, properties[name]) if name in properties else value
            for name, value in data.items()
        }
    return data


def _check_actions(actions: list[dict]) -> list[str]:
    """Check the rules between the fields of the actions."""
    errors: list[str] = []
    for index, action in enumerate(actions):
        where = f"actions[{index}]"
        kind = action["kind"]
        if kind == "move" and not action["new_target"]:
            errors.append(f"{where}.new_target: is required for the kind 'move'")
        if kind != "move" and action["new_target"]:
            errors.append(f"{where}.new_target: must be empty for the kind {kind!r}")
        if kind in ("add", "modify") and not action["content"]:
            errors.append(f"{where}.content: is required for the kind {kind!r}")
        for position, other in enumerate(action["depends_on"]):
            if other >= len(actions):
                errors.append(f"{where}.depends_on[{position}]: there is no action {other}")
            elif other == index:
                errors.append(f"{where}.depends_on[{position}]: an action cannot depend on itself")
    return errors


def parse_output(phase: str, text: str) -> tuple[Any, list[str]]:
    """Parse and check the output text of a model for a phase.

    Return ``(data, [])`` if the text is correct, and ``(None, errors)`` if
    it is not. The function does these checks in this order and stops at the
    first one that fails: the text is JSON; the data agrees with the schema
    of the phase; the data agrees with ``LIMITS`` and with the rules between
    the fields. Each enum value in the result has the spelling of the schema.

    Raise ``ValueError`` for an unknown phase. Bad model output never raises.
    """
    _check_phase(phase)
    if not isinstance(text, str):
        return None, ["$: the output is not text"]
    try:
        data = json.loads(text, parse_constant=_bad_constant)
    except (ValueError, RecursionError) as exc:
        return None, [f"$: the output is not JSON: {exc}"]

    schema = _schema(phase)
    data = _with_schema_spelling(data, schema)
    errors = schema_check.validate(data, schema)
    if errors:
        return None, errors

    errors = schema_check.validate(data, _limit_schema(phase))
    if phase == "consolidate" and not errors:
        errors = _check_actions(data["actions"])
    if errors:
        return None, errors
    return data, []
