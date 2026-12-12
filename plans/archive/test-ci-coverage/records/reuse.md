# Kickoff fixture reuse

## Scope

`tests/test_dream_kickoff.py` builds the same five synthetic files and initial Git refs once in `setUpClass`. It uses fixed commit dates, an empty Git template and isolated Git configuration. Each test copies the complete seed with `shutil.copytree` into its own temporary repository, including the index, objects and refs. Each test still gets its own temporary state directory. It does not use Git alternates, worktrees or hardlinks. All existing test bodies and assertions are unchanged. No product, dependency, workflow, control or release file changed.

The seed is class-owned and removed by unittest class cleanup. Its configuration and refs have no source-tree path. The Git initialization template is empty and Git global and system configuration are disabled during seed creation. The seed is never used as a test working tree. Tests can mutate their copies independently.

## Measurements and isolation

Same Linux runner and Python settings as [baseline](baseline.md), with `PYTHONPATH=src:tests`, bytecode writes disabled, network package installation disabled and no model calls. Wall seconds include process startup and all nine tests. Five sequential baseline runs passed: 1.455, 1.511, 1.460, 1.427, 1.544. Five candidate runs passed: 1.188, 1.205, 1.174, 1.207, 1.179. Median fell from 1.460 to 1.188 seconds, about 18.6%; the observed ranges do not overlap. This focused result is not a measurement of the full CI job. Windows timing remains pending.

The old setup executes nine Git commands in each of nine tests: 81 setup starts. An instrumented scratch probe observed nine seed starts and zero per-test setup starts for the candidate, a reduction of 72 per module run. It made two complete copies and compared all file hashes with the seed. It then changed a tracked file and created a Git branch in one copy. The seed and second copy retained their original hashes; the copied indexes had different inode numbers and no Git alternates file was present. This checks one representative mutation on Linux; Windows remains to be verified by its hosted job.

Schema and prompt reads already use process-local caches, as recorded in the baseline. Pricing and configuration tests exercise changing files and must keep their independent parses. No other shared fixture or assertion consolidation is claimed.

## Verification

The exact step gate passed: both records are nonempty and `python3 scripts/plan_preflight.py --all` reported zero errors. `bash scripts/gate.sh` passed twice; its timed run took 26.491 wall seconds and ran all 637 tests, context checks, index check, tracked secret guard and whitespace check. The baseline full-gate runs took 30.927, 27.825 and 26.350 seconds, so this single full-gate measurement does not establish a whole-gate improvement. Hosted checks on the exact candidate are still required before merge.
