---
id: f02-declare
status: done
depends_on: [f01-audit]
touches:
  - test-levels.toml
  - plans/test-levels/records/audit.md
  - tests/test_levels_parity.py
  - plans/test-levels/records/declare.md
  - plans/test-levels/steps/f02-declare.md
lane: none
requirements: [R2]
gate: test -s test-levels.toml && python3 tests/test_levels_parity.py && ! grep -q 'levels.regression' test-levels.toml && grep -q '^validator: ok$' plans/test-levels/records/declare.md && grep -q '^full-level: passed$' plans/test-levels/records/declare.md && grep -q '^ids-equal-to-audit: yes$' plans/test-levels/records/declare.md && grep -q '^verdict: fresh$' plans/test-levels/records/declare.md && grep -Eq '^runner-commit: [0-9a-f]{40}$' plans/test-levels/records/declare.md && (test ! -f scripts/build_indexes.py || python3 scripts/build_indexes.py --check) && python3 scripts/plan_preflight.py plans/test-levels && (test ! -f scripts/check_context.py || python3 scripts/check_context.py) && git diff --check
claimed_by: claude cli-default
claimed_at: "2026-12-15T16:07:36Z"
evidence: gate passed 2026-12-15 at tree 01c771b9b0dc (driver-verified)
---

# Declare the full level and check the head

## Change

- This repository may lack `scripts/build_indexes.py`, `scripts/check_context.py` or `plans/AGENTS.md`. Run a script only if it exists; the gate does the same. Create no `plans/AGENTS.md`. A `python3 -I` call with a literal path outside this worktree is allowed. To list or read files there, use the Glob and Read tools, not `ls` or `cat`.
- Find the runner as in `f01-audit`. Check `lib/levels.py`, `lib/checkpoint.py`, `lib/evidence.py` and `lib/suite_ids.py`.
- `test-levels.toml` (new, at the root): `schema_version = 1` and `[levels.full]` only. The commands are those of the hosted workflow, from the audit. `ids` from the audit. `timeout_minutes`: three times the median, at least 10. `ci_workflow` names the workflow file. A command that runs only in hosted CI goes in `ci_only`, not in `commands`. No `[levels.regression]`. No `[[escalate]]`.
- `tests/test_levels_parity.py` (new). Standard library only. Do not import runner code. It checks the keys that it uses and compares the commands of the workflow with the full level after the known differences (name each one). Test the comparison with a changed copy in memory: a changed, a new and a removed workflow command. Each one must be found.
- Report split. If the audit says `report-split: yes`, logs of the suite break the runner report. Keep the same discovery and give the report a buffer that prints after the suite: `python3 -c "import io,sys,unittest; s=io.StringIO(); r=unittest.TextTestRunner(stream=s,verbosity=2).run(unittest.defaultTestLoader.discover('<start dir>', pattern='<pattern>')); sys.stdout.write(s.getvalue()); sys.exit(not r.wasSuccessful())"`, with the environment prefix of the documented command (for example `PYTHONPATH=src`). Do not drop a stream with `2>/dev/null`. Run the audit tool again with that command and replace `plans/test-levels/records/audit.md` with its record. The parity test names this as a known difference from the workflow command.
- Write `plans/test-levels/records/declare.md` with a `gist` key in the front matter, then these lines. Write a line only after you proved it.
  - `runner-commit: <40-character commit of the runner>`
  - `validator: ok` after `python3 -I <runner>/lib/levels.py validate test-levels.toml` prints `levels: ok`.
  - `full-level: passed` after `python3 -I <runner>/lib/checkpoint.py check . test-levels <scratch>/rt/test-levels <head> --level full` ends with `CHECK PASSED`. Commit first.
  - `ids-equal-to-audit: yes` after `python3 -I <runner>/lib/suite_ids.py compare <audit IDs> <check IDs>` exits 0.
  - `verdict: fresh` after `python3 -I <runner>/lib/evidence.py status . test-levels <scratch>/rt/test-levels` prints `verdict fresh`.
- Add the commands, their times and each skipped check with its reason and next check. Hosted CI on the exact head is not run here.

## Do not change

- `.github/workflows/`, `controls.toml`, the pin, the gate and any existing plan. Any test. Any file outside `touches`.

## Done when

- The gate passes. Record the revision, the commands, the results and each skipped check in "Resume notes".

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

- Revision checked: `1fe38bb123ef6909c732c44223277846520574e2`. Runner: `4f353ef18f656c9edae0e703148a8f85d02a75aa`.
- Commands: `levels.py validate` (ok); `python3 tests/test_levels_parity.py` (6 tests OK); `checkpoint.py check ... --level full` (CHECK PASSED, 20.0 s); `suite_ids.py compare` (equal, 596 IDs); `evidence.py status` (verdict fresh).
- Skipped: hosted CI on the exact head (not run here; next: hosted `tests` workflow). The `context.yml` controls (not tests).
- Details are in `plans/test-levels/records/declare.md`.
