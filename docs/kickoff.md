# Kickoff readiness

Use the `dream-kickoff` skill when a repository is about to start a new project. It audits the repository with the coding agent you already use. It does not start a Dream API run. The agent can work against current code, tests, docs and Git rather than infer facts from a summary of an older run.

1. Start `/dream-kickoff` in Claude Code, `$dream-kickoff` in Codex, or ask Copilot to use the `/dream-kickoff` skill. You can also use the local inventory with `dream kickoff --json`.
2. Check memory accuracy, documentation, examples, agent instructions, the repository description and branch state. Inspect live sources and run the checks named by the repository. Keep useful history. Only fix verified problems in Markdown memory, root README.md, root AGENTS.md, selected root guides or current Markdown guides under docs/. Check [document scope](configuration.md#apply). Give one owner the final rebuild of generated indexes after parallel topic edits. Propose external wording and code plans separately. Leave functionality unchanged. A branch that looks stale still needs remote and PR evidence. Kickoff reports branch candidates but does not delete them.
3. If you authorize edits, work in a separate branch. Review the diff and run the existing repository checks. If you authorize publication, commit the fixes and use `dream kickoff --verify --json` before opening a draft PR. The agent leaves the PR open and never merges it. If no change is justified, no PR is needed.

`dream kickoff` reads the committed tree and the checkout's Git status. It groups repository paths by role. It does not open symlinks, traverse submodules, read native agent stores, fetch branches, or run repository scripts. The local base defaults to cached `origin/HEAD` or an unambiguous `main` or `master`. Give `--base REF` for a different base. A cached ref does not establish the current state on the remote.

`--verify` checks that the branch is separate and clean, has changes on top of the cached base tip, has a matching kickoff trailer on every commit, and passes `git diff --check`. Version 2 also checks the paths and Git modes of every kickoff commit. This catches a code change even if a later commit reverses it. Check the meaning of the diff separately. It does not replace project tests, secret checks, a review of the proposed changes, or verification of remote refs and PR state.


## Repeat runs

Read `repeat` in `dream kickoff --json` before auditing. The check compares Git trees, so a commit that changes no files does not justify another audit. It stops if a visible kickoff commit audited the same unchanged base tree or if the base still has the tree of a merged kickoff marker commit. It checks local and cached Git refs. The skill also checks open PRs and PRs closed without a merge, even if their branches were deleted.

Use `dream kickoff --marker` to get the exact commit trailer and PR body lines. Keep the trailer on every kickoff commit and in the commit message if you squash the PR. Without a trailer the squashed commit cannot be recognized by the local guard.

If an audit finds nothing to change, run `dream kickoff --record-clean` from a clean checkout of the audited base. This writes a record in the user state directory for this clone only and changes nothing in Git. The second inventory names the audited commit. Its `state` is null because there is no PR. A marker from an older kickoff version permits a new audit.

Use `dream kickoff --full-audit --json` to skip the guard deliberately. The output reports the override. This option does not fetch refs, change Git or make a model API call.
