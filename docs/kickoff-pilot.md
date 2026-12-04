# Kickoff pilot and memory comparison

On 2026-12-04, the operator ran kickoff on two public MCP repositories. The
baseline was the earlier Anthropic memory run. The direct audit checked the
same claims on the original commits, then checked the current default branch
before making any edit. The replay used the same Anthropic model tiers and
the same critique setting for each repository as its baseline. Native agent
stores and transcripts were out of scope. There was one sample per setting,
so these results do not establish a general model quality difference.

| Repository | Earlier memory run | Direct kickoff audit | Memory replay with cited excerpts |
| --- | --- | --- | --- |
| metadata_mcp | On `ab69e75`, proposed a new Docker note and said the memory folder was empty. The owner rejected it. | Found the memory files and Docker's SDK constraint on that commit. The live default tip `b0b16f5` had already changed the README and moved the constraint to the common requirements file. Used that tip to refresh existing setup and routing notes. No new Docker note. | On `ab69e75`, produced five recommendations without a patch. Some asked the reviewer to inspect facts already answerable locally, such as the accepted gist wording and the Docker test script. |
| pandoc_mcp | On `abebb94`, proposed checking matching skill copies and changing a valid legacy gist. The runner did not surface model critique. | Compared the copies and read the gist parser. Kept both. Found that the README Python examples used quotes that Python rejects. Fixed the examples and clarified the stdio registration paths. | On `abebb94`, gave one recommendation about the skill copies and no applicable patch. It did not find the broken examples. Critique returned no findings. |

The two standard replays cost USD 0.069682 and USD 0.045506 from returned
usage and the local price table. In both, the ordinary `dream review` command
read the saved validation on its first try. The replay removed the bad
applicable patch in this sample. It did not eliminate low-value
recommendations. A separate deterministic test verifies that a non-empty
critique appears beside the correct action in the report and JSON.

Neither MCP repository declared a formatter in the checked paths. The
audit did not impose one. Both worktrees passed the host context and secret
checks and their Docker gates, including MCP stdio. Before opening each PR,
`dream kickoff --verify` passed against the cached default tip. Branches
already checked out in linked worktrees were kept. The remote metadata
integration ref matched the head of a merged PR, but its linked worktree
was still present. No branch or worktree was deleted.

Use the kickoff workflow for changes that need code, tests, branch facts and
human judgment. The memory workflow remains a source of proposals. Do not
take more proposals or more reasoning as proof of better quality.
