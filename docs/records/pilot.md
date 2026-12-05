# First repository pilot

approved-on: 2026-12-04

The owner selected the public `metadata_mcp` repository and authorized Anthropic without agent transcripts. The pilot used standard API requests, a USD 2.00 run ceiling and no automatic retries. The operator kept critique off with the existing internal option because the CLI has no setting for it. No implementation file changed.

## Coverage

| Source | State | Found | Read | Excluded |
| --- | --- | ---: | ---: | ---: |
| Repository memory | Complete | 5 | 5 | 0 |
| Git history | Complete | 52 | 52 | 0 |
| Repository documents | Complete | 46 | 46 | 0 |
| Claude Code | No records. Session history off. | 0 | 0 | 0 |
| Codex | Six session records excluded by configuration. | 6 | 0 | 6 |
| GitHub Copilot | Disabled with session history off. Server-side memory is not accessible. | 0 | 0 | 0 |
| Earlier dreams | Complete. No prior runs. | 0 | 0 | 0 |
| Imported records | Unavailable. No import directory. | 0 | 0 | 0 |

The dry run found 103 records in scope and removed two duplicates. It reported no redactions. Three chunks contained 101 records with an estimated 52,557 input tokens before phase prompts.

## Run and decisions

- The dry-run estimate was USD 0.3276. The run estimate was USD 0.285103. Eight standard requests used USD 0.041749 based on returned token counts and the price table. The invoice was not checked.
- The standard run validated one `remember` action to add a file. The validator rejected no action. The owner rejected the one proposal and approved none. Nothing was applied. Git status, the working diff and the staged diff were unchanged.
- The proposal restated existing Docker documentation as new memory. It said the memory folder was empty, but the inventory found five files. It presented an uncertain dependency claim as guidance. The Dockerfile already gives the dependency constraint.
- The saved request shows that the stronger tier, Sonnet 5.5, produced this proposal. The consolidate request had candidate text and evidence identifiers, but no cited source excerpts. Its shared-memory section was empty. The output treated missing context as proof that the memory folder was empty. The action had low confidence and human-review flags, but it remained an applicable patch.
- The initial `dream review` failed because the immediate runner did not save `validation.json`. The operator revalidated the saved results and wrote the review artifacts with the existing code, without a model call. The recovered count matched the live run. The installed review command then recorded the owner's rejection.
- The unchanged rerun returned `no_new_input` and zero requests with the provider keys unset. This result does not test a rerun after applying a patch. There was no approved patch.

## Work that remains

- Persist the validation result before the immediate runner reports that review is ready. Add a test that runs the standard command and then starts a separate review command.
- Give consolidation bounded excerpts for the cited claims and accurate memory inventory. Prefer no patch when the evidence does not support one. Test both cases with fixed inputs.
- Measure whether critique or more model reasoning improves supported, useful proposals after the evidence change. Compare human acceptance, missed useful actions, unsupported claims and cost per accepted action on the same reviewed cases. This one rejected action does not measure a model's general quality.

This pilot tested the workflow and exposed defects. It did not pass a release quality check.

## Follow-up on a second repository

The owner requested another standard run on a different MCP repository on 2026-12-04. The operator selected the public `pandoc_mcp` repository. The run used the same Anthropic models with critique on. Native agent stores and transcripts were out of scope. This was a second observation, not a controlled comparison with the first pilot.

- The dry run found 79 records in scope: three repository memory files, 41 Git records and 35 document records. One duplicate was removed. Three chunks contained 78 records with an estimated 39,851 input tokens before phase prompts. The dry-run estimate was USD 0.4562.
- The run made ten standard requests. Its estimate was USD 0.297379 and its usage cost was USD 0.041188. The critique request cost USD 0.017546 of that total. The invoice was not checked.
- The run returned two recommendations and no applicable patch. One proposed checking or replacing the process that keeps two skill copies in sync. The copies were already identical. The other proposed changing a memory heading and adding an obsolescence note. The index builder already accepts both heading forms. Neither recommendation was applied. The target working tree stayed clean.
- The critique output flagged an unsupported claim in each recommendation. It identified missing evidence for the skill change and an existing condition in the memory note. It also treated the accepted legacy heading as a violation. The operator reviewed the saved critique output separately. The standard report did not show the findings or use them to change the review state.
- Normal review reproduced the missing `validation.json` failure. Local recovery used the existing validator and made no provider call.
- The combined usage cost of the two smoke tests and two repository runs was USD 0.132470.

Before paying for more reasoning, fix the evidence input and put the critique findings in the review. Compare quality and cost on the same human-reviewed cases after those changes.
