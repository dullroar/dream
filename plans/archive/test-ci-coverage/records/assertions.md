# Assertion map: kickoff fixture

No assertion or test is removed. The nine `test_dream_kickoff.KickoffTests` methods in the [baseline inventory](baseline.md) retain their original assertion statements and boundaries. The only shared work is creation of their common initial repository. Each test still receives its own working tree, Git metadata and temporary state directory. The Linux and Windows product jobs and local full gate consume all nine tests.

| Old test and assertion | Invariant or requirement | Fixture and boundary | Retained test | Consuming gates | Evidence |
| --- | --- | --- | --- | --- | --- |
| All nine kickoff tests; all original assertions | R2; Git preflight, clean and pending markers, divergence, and configuration isolation | Separate synthetic repository copy and state directory per test | Same test and assertion | Both product matrix jobs; local full gate | Focused runs and full gate in [reuse record](reuse.md) |

There is no removed assertion, no shared outcome, and no new prerequisite outside the existing unittest setup. Adapter, transaction, corrupt-input and privacy tests remain separate. The fixed-mutation check for a retained replacement assertion is not applicable because no assertion was replaced or removed. A separate scratch mutation checks fixture isolation.
