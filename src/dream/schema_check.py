"""Validate JSON data against a small subset of JSON Schema.

The package has no dependency, so this module replaces a JSON Schema library.

Supported keywords: ``type`` (a name or a list of names), ``properties``,
``required``, ``additionalProperties`` (boolean only), ``items``, ``enum``,
``const``, ``minLength``, ``maxLength``, ``minItems``, ``maxItems``,
``minimum``, ``maximum`` and ``pattern``.

The annotation keywords ``$schema``, ``$id``, ``title`` and ``description``
are permitted and have no effect. All other keywords raise ``ValueError``.
The module never ignores a rule silently.

Rules that agree with JSON Schema:

- A boolean is not an integer and not a number.
- A float with no fraction (for example ``2.0``) is an integer.
- A keyword applies only to its data type. For example, ``minLength`` has no
  effect on a number.
- ``pattern`` is a search, not a full match. Use ``^`` and ``$`` for a full
  match.
"""
from __future__ import annotations

import math
import re
from typing import Any

ROOT = "$"

_ANNOTATIONS = frozenset({"$schema", "$id", "title", "description"})
_TYPE_NAMES = frozenset(
    {"object", "array", "string", "integer", "number", "boolean", "null"}
)
_COUNT_KEYWORDS = ("minLength", "maxLength", "minItems", "maxItems")
_NUMBER_KEYWORDS = ("minimum", "maximum")
_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "pattern",
        *_COUNT_KEYWORDS,
        *_NUMBER_KEYWORDS,
    }
)


def validate(data: Any, schema: dict) -> list[str]:
    """Return the list of errors of ``data`` against ``schema``.

    An empty list means that the data is valid. Each error string starts with
    the location in the data, for example ``actions[2].target: ``. The
    location of the top value is ``$``.

    Raise ``ValueError`` if the schema has an unsupported keyword or a
    malformed rule. The function examines the full schema before it examines
    the data, so the result of this check does not depend on the data.
    """
    check_schema(schema)
    errors: list[str] = []
    _validate(data, schema, "", errors)
    return errors


def check_schema(schema: Any, where: str = "schema") -> None:
    """Raise ``ValueError`` if ``schema`` is not in the supported subset."""
    if not isinstance(schema, dict):
        raise ValueError(f"{where}: a schema must be an object")
    for keyword in schema:
        if keyword not in _KEYWORDS and keyword not in _ANNOTATIONS:
            raise ValueError(f"{where}: unsupported schema keyword {keyword!r}")

    if "type" in schema:
        names = schema["type"]
        if isinstance(names, str):
            names = [names]
        elif not isinstance(names, list) or not names:
            raise ValueError(f"{where}.type: must be a name or a list of names")
        for name in names:
            if not isinstance(name, str) or name not in _TYPE_NAMES:
                raise ValueError(f"{where}.type: unknown type {name!r}")

    if "properties" in schema:
        properties = schema["properties"]
        if not isinstance(properties, dict):
            raise ValueError(f"{where}.properties: must be an object")
        for name, sub in properties.items():
            check_schema(sub, f"{where}.properties.{name}")

    if "required" in schema:
        required = schema["required"]
        if not isinstance(required, list) or not all(
            isinstance(name, str) for name in required
        ):
            raise ValueError(f"{where}.required: must be a list of names")

    if "additionalProperties" in schema and not isinstance(
        schema["additionalProperties"], bool
    ):
        raise ValueError(
            f"{where}.additionalProperties: only true or false is supported"
        )

    if "items" in schema:
        check_schema(schema["items"], f"{where}.items")

    if "enum" in schema and not isinstance(schema["enum"], list):
        raise ValueError(f"{where}.enum: must be a list")

    for keyword in _COUNT_KEYWORDS:
        if keyword in schema:
            value = schema[keyword]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{where}.{keyword}: must be an integer, 0 or more")

    for keyword in _NUMBER_KEYWORDS:
        if keyword in schema and not _is_number(schema[keyword]):
            raise ValueError(f"{where}.{keyword}: must be a number")

    if "pattern" in schema:
        pattern = schema["pattern"]
        if not isinstance(pattern, str):
            raise ValueError(f"{where}.pattern: must be a string")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"{where}.pattern: invalid expression: {exc}") from exc


def _is_number(value: Any) -> bool:
    """Tell if the value is a JSON number. A boolean is not a number."""
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, int)


def _is_integer(value: Any) -> bool:
    return _is_number(value) and (isinstance(value, int) or value.is_integer())


def _has_type(value: Any, name: str) -> bool:
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "integer":
        return _is_integer(value)
    if name == "number":
        return _is_number(value)
    if name == "boolean":
        return isinstance(value, bool)
    return value is None


def _type_name(value: Any) -> str:
    """Return the JSON type name of a value, for an error message."""
    for name in ("null", "boolean", "integer", "number", "string", "array", "object"):
        if _has_type(value, name):
            return name
    return type(value).__name__


def _same(left: Any, right: Any) -> bool:
    """Compare two JSON values. ``True`` is not equal to ``1``."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if _is_number(left) and _is_number(right):
        return left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _same(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _same(left[key], right[key]) for key in left
        )
    return type(left) is type(right) and left == right


def _child(location: str, key: Any) -> str:
    if isinstance(key, int):
        return f"{location}[{key}]"
    return f"{location}.{key}" if location else str(key)


def _validate(data: Any, schema: dict, location: str, errors: list[str]) -> None:
    def fail(message: str) -> None:
        errors.append(f"{location or ROOT}: {message}")

    if "type" in schema:
        names = schema["type"]
        if isinstance(names, str):
            names = [names]
        if not any(_has_type(data, name) for name in names):
            fail(f"expected {' or '.join(names)}, found {_type_name(data)}")
            # The other rules assume the correct type. One error is sufficient.
            return

    if "const" in schema and not _same(data, schema["const"]):
        fail(f"must be {schema['const']!r}")

    if "enum" in schema and not any(_same(data, item) for item in schema["enum"]):
        fail(f"must be one of {schema['enum']!r}")

    if isinstance(data, str):
        if "minLength" in schema and len(data) < schema["minLength"]:
            fail(f"is shorter than {schema['minLength']} characters")
        if "maxLength" in schema and len(data) > schema["maxLength"]:
            fail(f"is longer than {schema['maxLength']} characters")
        if "pattern" in schema and re.search(schema["pattern"], data) is None:
            fail(f"does not match the pattern {schema['pattern']!r}")

    elif _is_number(data):
        if "minimum" in schema and data < schema["minimum"]:
            fail(f"is less than {schema['minimum']}")
        if "maximum" in schema and data > schema["maximum"]:
            fail(f"is more than {schema['maximum']}")

    elif isinstance(data, list):
        if "minItems" in schema and len(data) < schema["minItems"]:
            fail(f"has fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(data) > schema["maxItems"]:
            fail(f"has more than {schema['maxItems']} items")
        if "items" in schema:
            for index, item in enumerate(data):
                _validate(item, schema["items"], _child(location, index), errors)

    elif isinstance(data, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in data:
                errors.append(f"{_child(location, name)}: is required")
        for name, value in data.items():
            if name in properties:
                _validate(value, properties[name], _child(location, name), errors)
            elif schema.get("additionalProperties") is False:
                errors.append(f"{_child(location, name)}: is not an allowed property")
