---
id: 51-skills
status: done
depends_on: [01-research-harnesses, 19-cli-grammar]
touches:
  - skills/dream/SKILL.md
  - skills/dream-now/SKILL.md
  - tests/test_dream_skills.py
  - plans/dream-v1/steps/51-skills.md
lane: none
gate: bash scripts/gate.sh test_dream_skills.SkillTests.test_front_matter_is_valid test_dream_skills.SkillTests.test_skill_only_calls_the_cli test_dream_skills.SkillTests.test_skill_is_short test_dream_skills.SkillTests.test_no_polling_instruction test_dream_skills.SkillTests.test_both_skills_exist
claimed_by: ""
claimed_at: ""
evidence: "2026-12-03: the gate command of this step passed (550 tests OK, 2 skipped; the 5 named skill tests OK; gate ok). One SKILL.md for each skill uses only the name and description keys, so all three agents accept it."
---

# Write the two thin skills

Read `AGENTS.md` and `plans/dream-v1/plan.md` (sections "Decisions" and "Rules for all code steps") before you start.

## Change

- Read `docs/research/harnesses.md` for the skill format that each agent accepts. Write one `SKILL.md` that all three agents accept. If one file cannot serve all three, set the step to `blocked` and say why.
- `skills/dream/SKILL.md`: tell the agent to run `dream` in the current repository, show the output to the user, and explain it. To continue later: `dream status`, `dream collect`, `dream review`. The agent must not wait for the batch and must not poll.
- `skills/dream-now/SKILL.md`: the same for `dream-now`, then `dream review`.
- Both skills say: do not run `dream apply` or `dream authorize` unless the user asks for it in this conversation. Do not edit the files of the report by hand to apply them.
- A skill has no pipeline logic. It has fewer than 60 lines. The test checks that each command in a code block starts with `dream`.
- Write in Simplified Technical English.

## Required tests

Write these tests in `tests/test_dream_skills.py`. The gate runs each one by name, so the names must match. Add more tests where they help.

- `test_dream_skills.SkillTests.test_front_matter_is_valid`
- `test_dream_skills.SkillTests.test_skill_only_calls_the_cli`
- `test_dream_skills.SkillTests.test_skill_is_short`
- `test_dream_skills.SkillTests.test_no_polling_instruction`
- `test_dream_skills.SkillTests.test_both_skills_exist`

## Do not change

- Files outside `touches`. The `gate` command.
- `scripts/gate.sh`, the workflows and `controls.toml`.

## Already done by earlier steps

- `01-research-harnesses`: verify how the three coding agents store skills, memories and sessions.
- `19-cli-grammar`: define the full command grammar and one module for each command.

## Done when

- The gate passes.

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

(none)
