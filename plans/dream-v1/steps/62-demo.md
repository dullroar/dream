---
id: 62-demo
status: done
depends_on: [23-adapter-claude-code, 24-adapter-codex, 25-adapter-copilot, 42-review, 39-immediate-mode, 53-user-docs]
touches:
  - src/dream/demo.py
  - tests/fixtures/demo/**
  - docs/demo.md
  - docs/README.md
  - tests/test_dream_demo.py
  - plans/dream-v1/steps/62-demo.md
lane: none
gate: bash scripts/gate.sh test_dream_demo.DemoTests.test_demo_reconciles_three_agent_sources_and_nested_memory test_dream_demo.DemoTests.test_demo_patch_applies test_dream_demo.DemoTests.test_demo_makes_no_network_call test_dream_demo.DemoTests.test_demo_finds_each_planted_case
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step passed (596 product tests OK, 2 skipped; the 4 required tests OK; context checks and secret guard ok; 'gate ok')."
---

# Build the synthetic demonstration

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- `src/dream/demo.py`: `python3 -m dream.demo --out DIR` builds a temporary repository and a temporary home from `tests/fixtures/demo/` (or from data inside the module), runs the full immediate pipeline with `FakeProvider`, and writes the report, the manifest and the patch to `DIR`.
- Plant these cases in the fixture: the same lesson in the memories of all three agents; a memory that names a file that Git deleted; a contradiction between an agent memory and a file in `memory/`; a lesson that is only in a transcript; a procedure that a transcript repeats three times; a nested file `memory/area/topic.md`.
- The function given to `FakeProvider` is a small deterministic rule set that makes the expected actions from the evidence in the request. Say in `docs/demo.md` that the demonstration proves the pipeline and the contracts. It does not prove the quality of a real model.
- The test checks that the report has one action for each planted case, with evidence identifiers from the correct sources, and that `git apply --check` accepts the patch.
- Add `docs/demo.md` to `docs/README.md`.

## Required tests

Write these tests in `tests/test_dream_demo.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_demo.DemoTests.test_demo_reconciles_three_agent_sources_and_nested_memory`
- `test_dream_demo.DemoTests.test_demo_patch_applies`
- `test_dream_demo.DemoTests.test_demo_makes_no_network_call`
- `test_dream_demo.DemoTests.test_demo_finds_each_planted_case`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `23-adapter-claude-code`: read the Claude Code memories and sessions of one repository.
- `24-adapter-codex`: read the Codex memories and sessions of one repository.
- `25-adapter-copilot`: read the GitHub Copilot memories and sessions of one repository.
- `42-review`: write the report, the action manifest and the patch.
- `39-immediate-mode`: implement `dream-now`: the full pipeline with standard requests.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)

## Notes

- The synthetic data is in `src/dream/demo.py`, not in `tests/fixtures/demo/`, so that `python3 -m dream.demo` also works from an installed package.
- The Copilot memory is on the servers and no adapter can read it. The Copilot copy of the shared lesson is in a Copilot session.
