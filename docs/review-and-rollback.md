# Review, approve, apply and roll back

The tool proposes. A human approves. This document tells you how to review a run, how to approve or reject its actions, how to apply them and how to undo an apply.

## The life of a run

1. `dream` (batch) or `dream-now` (immediate) prepares the requests and sends them.
2. For a batch run, `dream collect` gets the results later. `dream status` shows the runs and their states.
3. The tool validates the model output against the real repository. The run becomes `ready_for_review`.
4. You review the run with `dream review`, and approve or reject each action.
5. `dream apply` writes the approved actions into the repository. The tool does not commit and does not push.

The states of a run are `prepared`, `submitted`, `running`, `partially_completed`, `validating`, `ready_for_review`, and the final states `applied`, `stale`, `failed`, `expired` and `cancelled`.

For the memory workflow (`dream` or `dream-now`), `--full-audit` reads all allowed sources again instead of using the saved changes. A change to prompt versions or document permissions also puts all available input in scope on the next dream in each repository. Later runs return to incremental processing.

## Review

```bash
dream review                  # the newest run that is ready for review
dream review --run RUN_ID     # one run
dream review --json           # print the action manifest as JSON
```

The command writes three files into the run directory and prints their paths:

- `report.md`: the result, the sources that were read, their coverage, and each proposed action with its evidence.
- `actions.json`: the action manifest. Each action has an identifier that the tool computes, its target, the hash of the target before the change and the decision.
- `proposed.patch`: eligible diffs for review. A pending diff is not permission to apply it.

The result of a run is one of: `changes proposed`, `no changes proposed`, `no new input`, `sources unavailable` or `processing failed`.

Some proposals are recommendations only (for example, a change to a native agent memory store or to a file outside the allowed paths). The tool never writes a recommendation. Do it by hand if you agree.

The report includes saved model critique findings when the critique phase ran and found issues. They are advisory. Compare each finding with the sources. A finding does not approve or reject an action.

## Review a correction

1. Check the original text and its source. For example, a commit that names a migration is a clue. Check the dependency and the import that the application uses. Keep a correct account of the old version in the history.
2. Check the scope of the claim. A batch may continue on a single file error but stop at a shared limit. Keep both cases. If a requirement conflicts with observed behavior, ask the owner to resolve it.
3. For `AGENTS.md`, compare the required action, scope, exceptions, permission and failure behavior before and after. Replace repeated emphasis with direct language. A shorter instruction that makes a required check optional is a defect. The report flags root `AGENTS.md` changes as high risk.
4. Check that no build, test or application uses the text as data. Paths alone cannot establish that. The skill checks live About text separately when online. A stale description needs a proposed replacement for the owner. A generated catalog needs a refresh from the corrected source.

For a generated README or AGENTS index, find the builder and its inputs. Assign separate topic files to parallel reviewers. Edit the topic and its gist. After the edits come together, one owner runs the trusted repository builder and its check, then reviews the diff. Repeat if a merge changed the inputs. The CLI can flag a stale index but does not run repository scripts.

[Selected documents](./configuration.md#apply) can only be modified. The model must cite the complete current text in its own consolidation request. A split, shortened, changed or redacted source cannot support a replacement. Dream checks the source and target again on apply. It leaves generated indexes with recognized markers and shared instruction blocks alone. Review the full diff for lost text. Mechanical checks cannot prove that wording preserves meaning.

## Review several repositories

Use a private log for the run. Record the repository, visibility, base commit, review scope, evidence, outcome and tests. Include repositories that need no edit. Never put one repository’s private notes in another. Keep the review of a completed repository closed when a later review improves the skill. Use the improvement on the remaining work.

When a guide describes a handoff, verify the producer and the consumer separately. For example, two servers can advertise the same CSV export name with different inputs. Check the registered server name, discovered schema, permissions and receiving tool. A catalog can include a server that a particular host has not registered. Treat a route table parsed by software as a runtime input. A Dream review can propose a plan to change it.

## Draft plans

A verified issue that needs code can yield one recommendation targeted at `plans/<slug>/plan.md`. The path is a label. Read the fenced draft in the report or `plan_draft` in the action manifest. It never enters the patch. You cannot approve it for apply.

Check for duplicate work and compare the draft with the target's [ralph-looper](./ralph-looper.md) template. The draft should include a goal and observable acceptance, a plan with risks and exclusions, and pending steps. Check each step ID, dependencies, touched files, lane and focused gate. Trace callers and generated files. Confirm the commands independently. A draft may have open questions. Adoption, preflight and execution are separate work outside Dream.

A gate can look valid in Markdown but lose its command when a reader supports only part of YAML. For example, a line-based reader can return just `>-` for a folded block. Inspect the target's parser and compare the full command with the value the runner would receive. Use one line when needed. Check syntax without executing the command. If you cannot establish what the runner reads, flag that gap in the draft.

## Approve and reject

```bash
dream review --approve ID1,ID2
dream review --reject ID3
```

- `--approve` records your approval of the actions. `dream apply` applies approved actions only.
- `--reject` records your rejection. A rejected action is not in the patch.
- The tool remembers the decisions across runs. A later dream does not propose a rejected action again without new evidence.

## Apply

```bash
dream apply --actions ID1,ID2 --dry-run   # do all checks, write nothing
dream apply --actions ID1,ID2
dream apply --all-approved
```

`--actions` and `--all-approved` exclude each other. Each selected action must be approved. Before it writes, the tool does a new validation:

- It takes the repository lock.
- It compares the SHA-256 hash of each target with the hash that the review recorded. If a target changed, it refuses.
- It applies the actions in the order of their dependencies.
- It writes only inside the allowed paths.
- All or nothing: it writes the new content to temporary files first. If one step fails, it restores the files that it replaced.

After the write, it checks the relative links in the changed files. It warns you about nearby indexes that list changed files and marked README or AGENTS indexes in parent folders, including the repository root. It prints the changed files with their hashes before and after, and the rollback instructions.

The tool never runs `git add`, `git commit` or `git push`. It never writes to a native agent memory store. Examine the change with `git diff` and commit it yourself.

## Stale runs and stale actions

A proposal is correct only for the content that the model saw.

- When a batch result arrives, the tool compares each target with its content at submit time. An action whose target changed is marked stale. `dream collect` reports the number of stale actions.
- `dream apply` refuses an action whose target hash changed after the review. The exit code is 6.
- A run that cannot be applied any more goes to the final state `stale`.
- A changed `HEAD` alone is not a refusal. If the hash of each target is the same, the apply continues and the tool tells you that `HEAD` changed.

To continue after a stale result, start a new dream. It reads the current content.

## Roll back

The apply prints the rollback instructions. They have these parts:

- The backup directory: `runs/<run id>/backup/` in the state directory. It holds a copy of each file that the apply changed or removed.
- For tracked files: a `git checkout -- <files>` command that restores them.
- For untracked files that the apply changed: copy them back from the backup directory.
- For new files that the apply added: delete them.

Because the tool does not commit, `git diff` and `git status` show the full change until you commit it. After you commit, use `git revert` as for any other commit.

`dream purge` can delete an old backup directory. Roll back before you purge.

## Cancel a run

```bash
dream cancel
dream cancel --run RUN_ID
```

Only a batch run can be cancelled. The tool asks the provider to cancel each open batch, then reports the real outcome. See [billing-and-retention.md](./billing-and-retention.md): a cancel does not delete data at the provider, and finished requests are billed.
