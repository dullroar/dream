---
id: 14-schema-check
status: done
depends_on: []
touches:
  - src/dream/schema_check.py
  - tests/test_dream_schema_check.py
  - plans/dream-v1/steps/14-schema-check.md
lane: none
gate: bash scripts/gate.sh test_dream_schema_check.SchemaCheckTests.test_required_and_types test_dream_schema_check.SchemaCheckTests.test_additional_properties_rejected test_dream_schema_check.SchemaCheckTests.test_enum_and_items test_dream_schema_check.SchemaCheckTests.test_error_names_the_location test_dream_schema_check.SchemaCheckTests.test_unsupported_keyword_is_an_error
claimed_by: ""
claimed_at: ""
evidence: "2026-12-02: the gate command of this step (bash scripts/gate.sh with the 5 named tests) passed: 86 tests OK (2 skipped), each named test OK, context checks ok, secret guard 0 findings, 'gate ok'."
---

# Validate JSON data against a small subset of JSON Schema

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/schema_check.py`: function `validate(data, schema)` returns a list of error strings. An empty list means valid. The package has no dependency, so this module replaces a JSON Schema library.
- Support these keywords: `type` (also a list of types), `properties`, `required`, `additionalProperties` (boolean only), `items`, `enum`, `const`, `minLength`, `maxLength`, `minItems`, `maxItems`, `minimum`, `maximum`, `pattern`.
- Each error string starts with the location in the data, for example `actions[2].target: `.
- A schema with a keyword that is not in the list (except `$schema`, `$id`, `title`, `description`) raises `ValueError`. The module must not ignore a rule silently.
- A boolean is not an integer and not a number.

## Required tests

Write these tests in `tests/test_dream_schema_check.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_schema_check.SchemaCheckTests.test_required_and_types`
- `test_dream_schema_check.SchemaCheckTests.test_additional_properties_rejected`
- `test_dream_schema_check.SchemaCheckTests.test_enum_and_items`
- `test_dream_schema_check.SchemaCheckTests.test_error_names_the_location`
- `test_dream_schema_check.SchemaCheckTests.test_unsupported_keyword_is_an_error`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- The repository skeleton: `src/dream/errors.py`, `src/dream/userdirs.py`, `src/dream/adapters/__init__.py`, `scripts/gate.sh`.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
