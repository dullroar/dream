# Kickoff readiness

Use the `dream-kickoff` skill when a repository is about to start a new project. It audits the repository with the coding agent you already use. It does not start a Dream API run. The agent can work against current code, tests, docs and Git rather than infer facts from a summary of an older run.

1. Start `/dream-kickoff` in Claude Code, `$dream-kickoff` in Codex, or ask Copilot to use the `/dream-kickoff` skill. You can also use the local inventory with `dream kickoff --json`.
2. Check memory accuracy, docs and examples, formatting standards, tests and branch state. Inspect live sources and run the checks named by the repository. Keep useful history. Fix only verified problems. A branch that looks stale still needs remote and PR evidence. Kickoff reports branch candidates but does not delete them.
3. If you authorize edits, work in a separate branch. Review the diff and run the existing repository checks. If you authorize publication, commit the fixes and use `dream kickoff --verify --json` before opening a draft PR. The agent leaves the PR open and never merges it. If no change is justified, no PR is needed.

`dream kickoff` reads the committed tree and the checkout's Git status. It groups repository paths by role. It does not open symlinks, traverse submodules, read native agent stores, fetch branches, or run repository scripts. The local base defaults to cached `origin/HEAD` or an unambiguous `main` or `master`. Give `--base REF` for a different base. A cached ref does not establish the current state on the remote.

`--verify` checks that the branch is separate and clean, has changes on top of the cached base tip, and passes `git diff --check`. It is useful before a PR. It does not replace project tests, secret checks, a review of the proposed changes, or verification of remote refs and PR state.
