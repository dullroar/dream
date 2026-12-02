#!/usr/bin/env bash
# Run the standard gate: all tests, the named tests, the context checks and the secret guard.
#
# Run me when: I finished a plan step, or before a pull request.
#
# Usage: gate.sh [UNITTEST_NAME...]
#   Each UNITTEST_NAME is a name such as test_dream_config or test_dream_config.ConfigTests.test_defaults.
#   A name that does not exist fails the gate. This proves that a required test is present.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/src:$PWD/tests${PYTHONPATH:+:$PYTHONPATH}"
python3 -m unittest discover -s tests -q
for name in "$@"; do
  python3 -m unittest -q "$name"
done
python3 scripts/check_context.py
python3 scripts/build_indexes.py --check
python3 scripts/secret_guard.py --tracked
git diff --check
echo "gate ok"
