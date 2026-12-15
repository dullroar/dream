# Audit record

base-commit: d7a93bf6e6aaba22e8bb79720035a939595ff69f
python-version: 3.12.3
suite-command: PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_dream_*.py' -v
id-format: unittest-verbose
runs: 3
ci-command: context.yml: python3 scripts/secret_guard.py --tracked
ci-command: context.yml: python3 scripts/secret_guard.py --range "$BASE_SHA..$HEAD_SHA"
ci-command: context.yml: python3 -m venv "$RUNNER_TEMP/controls-venv"
ci-command: context.yml: . "$RUNNER_TEMP/controls-venv/bin/activate"
ci-command: context.yml: sh scripts/controls-requirements.txt
ci-command: context.yml: echo "$RUNNER_TEMP/controls-venv/bin" >> "$GITHUB_PATH"
ci-command: context.yml: python3 -m deterministic_controls check --root . --profile ci --format json --report "$RUNNER_TEMP/controls.json"
ci-command: context.yml: python3 scripts/plan_preflight.py --all
ci-command: tests.yml: python -m unittest discover -s tests -p "test_dream_*.py" -v
run-1-seconds: 20.0
run-1-exit: 0
run-1-ids: 596
run-1-id-hash: fb9e5479fcb46c94
run-2-seconds: 21.8
run-2-exit: 0
run-2-ids: 596
run-2-id-hash: fb9e5479fcb46c94
run-3-seconds: 24.6
run-3-exit: 0
run-3-ids: 596
run-3-id-hash: fb9e5479fcb46c94
report-split: no
median-seconds: 21.8
ids-equal: yes
result: pass

## Notes

- Tests that hosted CI does not run: tests in `tests/` that do not match `test_dream_*.py`. The audit command uses the same pattern as `tests.yml`, so it has the same test set. CI runs it on Linux and Windows; this audit ran on Linux only.
- Commands that were not run on the host: the `context.yml` commands. They are controls and secret checks, not tests. The `deterministic_controls` commands need the pinned venv from `scripts/controls-requirements.txt`, which the audit did not install.
- The `tests.yml` job sets `PYTHONPATH: src`. The suite command has the same prefix.
- Median time of three runs: 21.8 seconds (20.0, 21.8, 24.6). All three runs have 596 test IDs with the same hash.
