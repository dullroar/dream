# test-levels: specification

The requirements come from the rollout table of the parent plan `test-scheduling` in `ralph-looper` (rollout, "Migration for each shape"), shape `short-suite`.

## Requirements

### R1. The audit records the base and the full suite

- The record has the base commit, the CI commands, the suite time of three runs and the test IDs of the full suite.
- Acceptance check: the gate of `f01-audit`.

### R2. The repository declares its test levels

- `test-levels.toml` and a parity test, with the commands of the audit. The full level passes and its evidence is fresh.
- Acceptance check: the gate of `f02-declare`.

## Limits

The executor changes only the files in the `touches` of its step. The executor does not weaken a check, change a gate, push or publish.
