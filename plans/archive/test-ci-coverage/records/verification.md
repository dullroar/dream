# Verification

## Scope and local checks

The measured baseline is `4e29c95011263a754f9bcf43a40a5bff88bfab7a`. The measured candidate is `0da4f958f195c67c3c6aaebe9f2771e7fea1ed6a`. The subsequent review decision commit `8f578ff1d4a5c01b62dd8e3d3e4190ce26198401` changes only the review record and step 03 status. The verification record itself is a later uncommitted change. Do not treat the measured candidate as the final PR head.

On Linux x86_64, Python 3.12.3 and Git 2.43.0, unittest discovery collected the same 637 IDs at both snapshots. There were zero added or removed IDs. This includes the 596 product IDs listed in the [baseline](baseline.md) and 41 local control tests. All six local full-gate runs passed all 637 tests without skips. The gate also passed context checks, generated-index check, tracked secret guard and whitespace check. Successful unittest subtests are reported under their parent IDs; no independent subtest count or code coverage measurement was captured. No assertions were removed; the [assertion record](assertions.md) maps the unchanged kickoff tests and their gates. The source diff retains every existing kickoff test body and assertion.

Three pairs ran in alternating baseline/candidate order in separate Git-rooted snapshots with the same ready pinned controls cache and environment. Bytecode writes and package network installs were disabled. Wall seconds include the whole `bash scripts/gate.sh` execution:

| Pair | Baseline | Candidate |
| --- | ---: | ---: |
| 1 | 27.653 | 27.604 |
| 2 | 28.276 | 28.142 |
| 3 | 28.444 | 29.186 |
| Median | 28.276 | 28.142 |
| Range | 27.653–28.444 | 27.604–29.186 |

The 0.134 second median difference is smaller than the observed spread. These runs do not establish a full-gate improvement. The focused kickoff experiment reduced median Linux module time from 1.460 to 1.188 seconds across five runs per side, and setup Git starts from 81 to 9. The [reuse record](reuse.md) describes the independent-copy scratch mutation and its limits. No mutation of a retained replacement assertion was applicable: no assertion was removed or replaced. Windows performance is not inferred from Linux.

## CI and review

A tree comparison from baseline to measured candidate found no changes to `.github/workflows`, `scripts/gate.sh`, `scripts/controls-requirements.txt`, `controls.toml`, or `src/dream`. The baseline records the workflow triggers, permissions, action pins, artifact behavior and successful baseline Linux and Windows jobs. Baseline Windows ran 596 product tests with 15 platform skips, listed with reasons in the [baseline](baseline.md). The product-only hosted command is contained in the broader local discovery but has separate hosted Linux and Windows executions. No release or deploy workflow is present.

Branch protection was disabled and no required contexts were reported at baseline. This does not waive the plan requirement for fresh successful `context`, `tests (ubuntu-latest)` and `tests (windows-latest)` checks on the exact final candidate. Hosted candidate results, latest attempts and final head are pending. No publish or deploy event was run. The independent review and its decision are recorded in [review.md](review.md); the fixed review preceded this record. Any later material change needs its own review and checks.

## Hosted implementation candidate

[PR #7](https://github.com/dullroar/dream/pull/7) had base `4e29c95011263a754f9bcf43a40a5bff88bfab7a`, implementation head `8f578ff1d4a5c01b62dd8e3d3e4190ce26198401` and synthetic candidate `dd21414d83b6572ec94d6f1f09fdaae9ddbee4db`. The candidate had the recorded base and head parents and its tree matched the head tree.

- `.github/workflows/context.yml` attempt 1 completed with `context` (success). [Actions run](https://github.com/dullroar/dream/actions/runs/49017055775)
- `.github/workflows/tests.yml` attempt 1 completed with `tests (windows-latest)` (success), `tests (ubuntu-latest)` (success). [Actions run](https://github.com/dullroar/dream/actions/runs/49017055698)

The archive update requires an independent exact-head run before merge. The PR keeps that final hosted result and merge record.

The hosted product logs contained the same 596 test IDs on each platform as baseline, with the same 15 Windows skips and no Linux skips. The single Windows observations were 227.989 seconds at baseline and 275.350 seconds on the implementation candidate. These ran on separate hosted runners and are descriptive only. The focused improvement is measured on Linux.
