# The synthetic demonstration

The demonstration runs the full immediate pipeline of `dream` on synthetic data. It makes no network call and spends no money.

## What the demonstration proves

The demonstration proves the pipeline and the contracts: the source adapters, the snapshot, the prepare step, the requests, the three phases, the validation, the report, the action manifest and the patch.

The demonstration does not prove the quality of a real model. A small deterministic rule set gives the model output. A real model can give different and worse proposals. The pilot on a real repository is the human check of the quality.

## Run it

```sh
python3 -m dream.demo --out DIR
```

`DIR` gets three files:

- `report.md`: the report for a human.
- `actions.json`: the action manifest.
- `proposed.patch`: the patch for `git apply`.

By default, the tool makes a temporary work directory and deletes it after the run. To keep the temporary repository and home directory, add `--work WORK`. `WORK` must be empty or must not exist. Then you can run `git apply --check` with the patch in `WORK/repo`.

The command prints one line for each planted case and the result of `git apply --check`. The exit code is 0 when Git accepts the patch.

## What the demonstration does

1. It makes a temporary Git repository with two commits, and a temporary home directory. All data comes from the module `src/dream/demo.py`.
2. It writes the stores of Claude Code, Codex and GitHub Copilot into the temporary home directory.
3. It sets `DREAM_CONFIG_DIR` and `DREAM_STATE_DIR` to the temporary directory. It does not read or write your configuration, your state or your home directory. It restores the variables after the run.
4. It authorizes the temporary clone for the provider name `openai`, with the session transcripts.
5. It runs `dream now` in the process with `FakeProvider`. The fake provider sends nothing. The prices come from a synthetic price table.
6. It writes the report, the manifest and the patch, and copies them to `DIR`.
7. It runs `git apply --check` with the patch in the temporary repository.

## The planted cases

The synthetic data has six cases. Each case gives one action in the report.

| Case | Evidence | Action |
| --- | --- | --- |
| `shared-lesson` | The same lesson is in the Claude Code memory, in the Codex memory and in a Copilot session. | Add `memory/format-check.md`. |
| `deleted-file` | `memory/build.md` names `tools/old_lint.sh`. A Git commit deleted that script. | Modify `memory/build.md`: remove the line. |
| `contradiction` | The Claude Code memory gives port 8080 for the test server. `memory/testing.md` gives port 9090. | Modify `memory/testing.md` with an open question. The action has a conflict that needs a human decision. |
| `transcript-lesson` | A lesson is only in a Codex session transcript. | Add `memory/release-tags.md`. |
| `repeated-procedure` | A Claude Code session gives the same procedure three times. | Add `memory/procedures/regenerate-fixtures.md`. |
| `nested-memory` | The nested file `memory/area/topic.md` has no `gist` front matter. | Modify `memory/area/topic.md`: add the front matter. |

The Copilot memory is on the GitHub servers. No adapter can read it (see [adapter-limits.md](./adapter-limits.md)). For this reason, the Copilot copy of the shared lesson is in a Copilot session, not in a Copilot memory.

## The rule set

The class `DemoRules` in `src/dream/demo.py` is the function of the fake provider.

- In the extract phase, it reads each evidence block of the request with fixed text patterns. It gives one observation for each match, with the evidence identifiers of the block. It keeps the facts that it sees: the memory files, the deleted paths and the claims.
- In the consolidate phase, it gives one action for each planted case. It gives the action in the first request that has a candidate of the case. The evidence of the action can come from more than one extract request.
- In the critique phase, it gives no finding.

The rules are text patterns. They are not a model. They only find the planted cases.

## The test

`tests/test_dream_demo.py` runs the demonstration. It checks these results:

- The report has one action for each planted case.
- The evidence identifiers of each action come from the correct sources.
- `git apply --check` accepts the patch.
- The demonstration makes no network call.
