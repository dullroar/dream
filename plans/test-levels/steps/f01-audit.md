---
id: f01-audit
status: done
depends_on: []
touches:
  - plans/test-levels/records/audit.md
  - plans/AGENTS.md
  - plans/test-levels/steps/f01-audit.md
lane: none
requirements: [R1]
gate: test -s plans/test-levels/records/audit.md && grep -Eq '^base-commit: [0-9a-f]{40}$' plans/test-levels/records/audit.md && grep -q '^ci-command: ' plans/test-levels/records/audit.md && grep -Eq '^run-3-seconds: [0-9.]+$' plans/test-levels/records/audit.md && (grep -q '^result: pass$' plans/test-levels/records/audit.md || grep -q '^report-split: yes$' plans/test-levels/records/audit.md) && (test ! -f scripts/build_indexes.py || python3 scripts/build_indexes.py --check) && python3 scripts/plan_preflight.py plans/test-levels && (test ! -f scripts/check_context.py || python3 scripts/check_context.py) && git diff --check
claimed_by: ""
claimed_at: ""
evidence: "Gate passed on 2026-12-15. Audit run: audit.py with suite command PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_dream_*.py' -v. Result pass, 3 runs, 596 equal IDs, median 21.8 s. Record in plans/test-levels/records/audit.md."
---

# Audit the base state and the test IDs

## Change

- This repository may lack `scripts/build_indexes.py`, `scripts/check_context.py` or `plans/AGENTS.md`. Run a script only if it exists; the gate does the same. Create no `plans/AGENTS.md`. A `python3 -I` call with a literal path outside this worktree is allowed. To list or read files there, use the Glob and Read tools, not `ls` or `cat`.
- If `scripts/build_indexes.py` exists, run it first. Commit.
- Find the runner (see `plan.md`). Check that `plans/test-scheduling/pilot/audit.py` and `lib/suite_ids.py` exist there.
- Find the command of the full suite: the one that the hosted workflow runs.
- Run the audit with that command. It makes three runs:
  `python3 -I <runner>/plans/test-scheduling/pilot/audit.py --target . --suite-cmd "<the suite command>" --out <scratch>/audit.md --scratch <new empty directory>`
- Copy the record to `plans/test-levels/records/audit.md`. Add a section `## Notes`: each test that hosted CI does not run, each command that you could not run on the host, and the median time. Write `none` if there is nothing.
- If the three ID lists differ (`ids-equal: no`, exit 1), do not run again to get a pass. Set this step `blocked` and write the `id-differs` lines in "Resume notes".
- If the tool reports `report-split: yes` (exit 2), run it once more with the buffered form of the same command, which prints the runner report after the suite: `python3 -c "import io,sys,unittest; s=io.StringIO(); r=unittest.TextTestRunner(stream=s,verbosity=2).run(unittest.defaultTestLoader.discover('<start dir>', pattern='<pattern>')); sys.stdout.write(s.getvalue()); sys.exit(not r.wasSuccessful())"`, with the environment prefix of the documented command. Keep the record of that run and name both commands in the notes. Do not drop a stream with `2>/dev/null`.

## Do not change

- Any file except the record, the index and this step file. The gate. The code or the tests.

## Done when

- The gate passes. Record the revision, the command and the result in "Resume notes".

## Record

Set `status: done`. Fill `evidence` with the gate command, the result and the date.
If you cannot finish, write "Resume notes" below. Keep the status `in_progress`.

## Resume notes

- Revision of the audit: `d7a93bf6e6aaba22e8bb79720035a939595ff69f` (committed state of the target).
- Commands run: `python3 scripts/build_indexes.py` (index refreshed, committed); the audit command above (exit 0, `result: pass`); the gate (pass).
- Skipped: the `context.yml` controls commands (not tests; the pinned venv was not installed). Windows run (host is Linux). Risk: low. Next verification: hosted CI.
