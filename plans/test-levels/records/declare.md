---
gist: "Read me when: you check the proof that the full test level of this repository is declared and passes on a checked head."
---

# Declare record

runner-commit: 4f353ef18f656c9edae0e703148a8f85d02a75aa
validator: ok
full-level: passed
ids-equal-to-audit: yes
verdict: fresh

## Proof

- Checked head: `1fe38bb123ef6909c732c44223277846520574e2` (tree `804236da7c36`). It holds `test-levels.toml` and the parity test. This record and the step file came after it. They change the tree, so the driver runs the acceptance check again on the final plan head.
- `python3 -I <runner>/lib/levels.py validate test-levels.toml`: `levels: ok`.
- `python3 -I <runner>/lib/checkpoint.py check . test-levels <scratch>/rt/test-levels <head> --level full`: command 1 took 20.0 s. Result: `CHECK PASSED`.
- `python3 -I <runner>/lib/suite_ids.py compare <audit IDs> <check IDs>`: `equal: 596 IDs before, 596 IDs after`.
- `python3 -I <runner>/lib/evidence.py status . test-levels <scratch>/rt/test-levels`: `verdict fresh`, 0 commits since the record.
- `python3 tests/test_levels_parity.py`: 6 tests, OK.

## Known differences between the workflow and the full level

- The workflow sets `PYTHONPATH: src` in an `env:` block. The level command has it as a prefix.
- The workflow calls `python`. The level command calls `python3`.
- Shell quotes differ (`"test_dream_*.py"` and `'test_dream_*.py'`).
- The report is not split (`report-split: no`), so no report buffer is used.

## Skipped checks

- Hosted CI on the exact head: not run here. Risk: the Windows job can differ. Next check: the hosted `tests` workflow on the final head.
- The `context.yml` commands (secret guard, controls venv): not part of the level. They are controls, not tests. Next check: hosted `context` workflow.
