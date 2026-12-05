"""Tests for the small JSON Schema validator.

Run me when: I change src/dream/schema_check.py.
"""
import unittest

from dream.schema_check import validate

ACTIONS_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Example",
    "type": "object",
    "required": ["actions"],
    "additionalProperties": False,
    "properties": {
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["kind", "target"],
                "additionalProperties": False,
                "properties": {
                    "kind": {"enum": ["add", "edit", "delete"]},
                    "target": {"type": "string", "minLength": 1},
                },
            },
        },
    },
}


class SchemaCheckTests(unittest.TestCase):
    def test_required_and_types(self):
        schema = {
            "type": "object",
            "required": ["name", "count"],
            "properties": {
                "name": {"type": "string"},
                "count": {"type": "integer"},
                "ratio": {"type": "number"},
                "note": {"type": ["string", "null"]},
                "flag": {"type": "boolean"},
            },
        }
        good = {"name": "a", "count": 2, "ratio": 0.5, "note": None, "flag": True}
        self.assertEqual(validate(good, schema), [])
        self.assertEqual(validate({"name": "a", "count": 2.0, "ratio": 1}, schema), [])

        self.assertEqual(validate({"name": "a"}, schema), ["count: is required"])
        self.assertEqual(
            validate({}, schema), ["name: is required", "count: is required"]
        )
        self.assertEqual(
            validate({"name": 1, "count": "2"}, schema),
            [
                "name: expected string, found integer",
                "count: expected integer, found string",
            ],
        )
        self.assertEqual(
            validate({"name": "a", "count": 1.5}, schema),
            ["count: expected integer, found number"],
        )
        self.assertEqual(
            validate({"name": "a", "count": 1, "note": 3}, schema),
            ["note: expected string or null, found integer"],
        )
        self.assertEqual(
            validate({"name": "a", "count": 1, "flag": 0}, schema),
            ["flag: expected boolean, found integer"],
        )
        self.assertEqual(validate([], schema), ["$: expected object, found array"])

    def test_boolean_is_not_a_number(self):
        self.assertEqual(
            validate(True, {"type": "integer"}),
            ["$: expected integer, found boolean"],
        )
        self.assertEqual(
            validate(False, {"type": "number"}),
            ["$: expected number, found boolean"],
        )
        self.assertEqual(validate(True, {"type": ["integer", "boolean"]}), [])
        # A numeric limit has no effect on a boolean.
        self.assertEqual(validate(True, {"minimum": 5}), [])
        # True is not equal to 1 in an enum or a const.
        self.assertEqual(len(validate(True, {"enum": [1]})), 1)
        self.assertEqual(len(validate(1, {"const": True})), 1)
        self.assertEqual(len(validate(0, {"enum": [False]})), 1)
        self.assertEqual(validate(False, {"enum": [False]}), [])

    def test_additional_properties_rejected(self):
        schema = {
            "type": "object",
            "properties": {"a": {"type": "string"}},
            "additionalProperties": False,
        }
        self.assertEqual(validate({"a": "x"}, schema), [])
        self.assertEqual(
            validate({"a": "x", "b": 1}, schema), ["b: is not an allowed property"]
        )
        # With no "properties", each property is an additional property.
        self.assertEqual(
            validate({"b": 1}, {"additionalProperties": False}),
            ["b: is not an allowed property"],
        )
        # The default and the value true permit additional properties.
        permissive = dict(schema, additionalProperties=True)
        self.assertEqual(validate({"a": "x", "b": 1}, permissive), [])
        del permissive["additionalProperties"]
        self.assertEqual(validate({"a": "x", "b": 1}, permissive), [])

    def test_enum_and_items(self):
        schema = {"type": "array", "items": {"enum": ["add", "edit", 3, None]}}
        self.assertEqual(validate(["add", 3, None, "edit"], schema), [])
        self.assertEqual(validate([], schema), [])
        errors = validate(["add", "remove", 4], schema)
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith("[1]: must be one of "))
        self.assertTrue(errors[1].startswith("[2]: must be one of "))

        typed = {"type": "array", "items": {"type": "integer"}}
        self.assertEqual(
            validate([1, "2", 3, True], typed),
            [
                "[1]: expected integer, found string",
                "[3]: expected integer, found boolean",
            ],
        )

    def test_const(self):
        self.assertEqual(validate("v1", {"const": "v1"}), [])
        self.assertEqual(validate("v2", {"const": "v1"}), ["$: must be 'v1'"])
        self.assertEqual(validate({"a": [1]}, {"const": {"a": [1]}}), [])
        self.assertEqual(len(validate({"a": [True]}, {"const": {"a": [1]}})), 1)

    def test_limits_and_pattern(self):
        text = {"type": "string", "minLength": 2, "maxLength": 4, "pattern": "^[a-z]+$"}
        self.assertEqual(validate("abc", text), [])
        self.assertEqual(validate("a", text), ["$: is shorter than 2 characters"])
        self.assertEqual(validate("abcde", text), ["$: is longer than 4 characters"])
        self.assertEqual(
            validate("AB", text), ["$: does not match the pattern '^[a-z]+$'"]
        )
        # A pattern is a search, not a full match.
        self.assertEqual(validate("xxabxx", {"pattern": "ab"}), [])

        items = {"type": "array", "minItems": 1, "maxItems": 2}
        self.assertEqual(validate([1], items), [])
        self.assertEqual(validate([], items), ["$: has fewer than 1 items"])
        self.assertEqual(validate([1, 2, 3], items), ["$: has more than 2 items"])

        number = {"type": "number", "minimum": 0, "maximum": 1.5}
        self.assertEqual(validate(0, number), [])
        self.assertEqual(validate(1.5, number), [])
        self.assertEqual(validate(-1, number), ["$: is less than 0"])
        self.assertEqual(validate(2, number), ["$: is more than 1.5"])

        # A keyword applies only to its data type.
        self.assertEqual(validate(7, {"minLength": 3, "minItems": 3}), [])
        self.assertEqual(validate("text", {"minimum": 3, "maxItems": 0}), [])

    def test_error_names_the_location(self):
        data = {
            "actions": [
                {"kind": "add", "target": "memory/a.md"},
                {"kind": "edit", "target": "memory/b.md"},
                {"kind": "move", "target": 5, "extra": True},
                {"kind": "delete"},
            ],
        }
        errors = validate(data, ACTIONS_SCHEMA)
        self.assertEqual(len(errors), 4)
        self.assertTrue(errors[0].startswith("actions[2].kind: "), errors[0])
        self.assertEqual(errors[1], "actions[2].target: expected string, found integer")
        self.assertEqual(errors[2], "actions[2].extra: is not an allowed property")
        self.assertEqual(errors[3], "actions[3].target: is required")

        nested = {"type": "array", "items": {"type": "array", "items": {"type": "null"}}}
        self.assertEqual(
            validate([[None], [None, 0]], nested),
            ["[1][1]: expected null, found integer"],
        )
        self.assertEqual(validate(1, {"type": "string"})[0].split(": ")[0], "$")

    def test_unsupported_keyword_is_an_error(self):
        for keyword, value in (
            ("oneOf", [{"type": "string"}]),
            ("$ref", "#/definitions/a"),
            ("format", "date"),
            ("exclusiveMinimum", 0),
            ("uniqueItems", True),
            ("patternProperties", {}),
            ("minlength", 1),
        ):
            with self.subTest(keyword=keyword):
                with self.assertRaises(ValueError) as caught:
                    validate("x", {"type": "string", keyword: value})
                self.assertIn(keyword, str(caught.exception))

        # The annotation keywords are permitted.
        annotated = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://example.invalid/a.json",
            "title": "A",
            "description": "An example.",
            "type": "string",
        }
        self.assertEqual(validate("x", annotated), [])

        # The check covers the full schema. It does not depend on the data.
        deep = {
            "type": "object",
            "properties": {"a": {"type": "array", "items": {"anyOf": []}}},
        }
        with self.assertRaises(ValueError) as caught:
            validate({}, deep)
        self.assertIn("schema.properties.a.items", str(caught.exception))

    def test_malformed_rule_is_an_error(self):
        for schema in (
            {"additionalProperties": {"type": "string"}},
            {"type": "text"},
            {"type": []},
            {"required": "name"},
            {"properties": []},
            {"items": [{"type": "string"}]},
            {"items": True},
            {"enum": "a"},
            {"minLength": -1},
            {"maxItems": True},
            {"minimum": "0"},
            {"pattern": "("},
        ):
            with self.subTest(schema=schema):
                with self.assertRaises(ValueError):
                    validate(None, schema)
        with self.assertRaises(ValueError):
            validate(None, True)


if __name__ == "__main__":
    unittest.main()
