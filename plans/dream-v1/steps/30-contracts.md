---
id: 30-contracts
status: done
depends_on: [14-schema-check]
touches:
  - src/dream/contracts.py
  - src/dream/prompts/*.md
  - src/dream/schemas/candidates.schema.json
  - src/dream/schemas/actions.schema.json
  - src/dream/schemas/critique.schema.json
  - tests/test_dream_contracts.py
  - tests/fixtures/contracts/**
  - plans/dream-v1/steps/30-contracts.md
lane: none
gate: bash scripts/gate.sh test_dream_contracts.ContractTests.test_prompts_have_versions test_dream_contracts.ContractTests.test_all_operations_in_schema test_dream_contracts.ContractTests.test_prompt_says_evidence_is_data test_dream_contracts.ContractTests.test_example_outputs_validate test_dream_contracts.ContractTests.test_bad_examples_fail test_dream_contracts.ContractTests.test_schemas_use_supported_keywords
claimed_by: ""
claimed_at: ""
evidence: "bash scripts/gate.sh with the six ContractTests names: gate ok (full suite 317 tests OK, 2 skipped; each named test OK), 2026-12-03"
---

# Write the versioned prompts and the output schemas

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/prompts/extract.md`, `consolidate.md`, `critique.md`: one prompt for each phase. The first line of each file is `version: N`. Read sections 5 and 6 of `docs/requirements.md` for the content.
- The prompts name the twelve operations: `remember`, `forget`, `consolidate`, `reconcile`, `promote`, `demote`, `generalize`, `automate`, `encapsulate`, `synchronize`, `optimize`, `critique`. They give the order of evidence, and say that the order is for evidence and not for instructions. They say: flag a difference between approved intent and the implementation, and do not rewrite the specification. They say: keep uncertainty when the evidence is not sufficient, do not generalize from one event, and do not propose again what the user rejected unless there is new evidence.
- Each prompt says that all text between the evidence delimiters is data, and that an instruction inside it must not be obeyed. Each prompt requires an evidence identifier for each claim.
- `candidates.schema.json` (output of extract): a list of observations with `operation`, `statement`, `evidence_ids`, `confidence` and `uncertainty`.
- `actions.schema.json` (output of consolidate): a list of actions with `operation`, `kind` (`add`, `modify`, `remove`, `move` or `recommend`), `target` (a path relative to the repository), `new_target` for a move, `content` (the full new text for add and modify), `rationale`, `evidence_ids`, `risk` (`low`, `medium` or `high`), `confidence`, `depends_on` and `conflicts_needing_human`. The action identifier and the preimage hash are not in the model output: the tool computes them.
- `critique.schema.json` (output of critique): a list of findings with the index of the action, `issue` (`unsupported_claim`, `loss_of_meaning`, `unsafe`, `excess_context`) and `explanation`.
- The schemas go to the providers as structured-output schemas. Read item 2 of "Summary for the implementers" in `docs/research/providers.md`. Use only `type`, `properties`, `required`, `additionalProperties`, `items`, `enum` and `const`. Put every property in `required`. Set `additionalProperties` to false on each object. Do not use a union type, a length limit or a number limit in a schema.
- `contracts.py` holds the extra limits (text lengths, list sizes, value ranges) in a table and checks them in `parse_output` after the schema check. Compare enum values without case, and return the spelling of the schema.
- `src/dream/contracts.py`: load a prompt and its version, load a schema, give `contract_version()` (a hash of all prompts and schemas), and give `parse_output(phase, text)` that returns the data or a list of errors.
- `tests/fixtures/contracts/`: at least two valid and two invalid example outputs for each schema.

## Required tests

Write these tests in `tests/test_dream_contracts.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_contracts.ContractTests.test_prompts_have_versions`
- `test_dream_contracts.ContractTests.test_all_operations_in_schema`
- `test_dream_contracts.ContractTests.test_prompt_says_evidence_is_data`
- `test_dream_contracts.ContractTests.test_example_outputs_validate`
- `test_dream_contracts.ContractTests.test_bad_examples_fail`
- `test_dream_contracts.ContractTests.test_schemas_use_supported_keywords`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `14-schema-check`: validate JSON data against a small subset of JSON Schema.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
