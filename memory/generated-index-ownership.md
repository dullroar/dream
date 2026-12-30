---
gist: "Read me when: a dream finds stale README or AGENTS indexes, or several agents need to update related topics."
---

# One writer for each generated index

On 2026-12-30, the MCP documentation review found both hand-written README files and generated README sections. The file name alone does not identify the source. Some repositories keep the memory index in AGENTS.md and use README.md as a link. Other folders have a generated context index in README.md.

Check the markers and the repository's index builder. Separate independent edits by topic file. Update the existing topic and its gist. Give one person or agent the job of rebuilding shared indexes after the edits come together. Run the repository's index check and inspect the diff. Repeat after a merge if the input set changed.

A scheduled workflow can own part of a profile README. Look for paired comments such as `REPOS:START` and `REPOS:END`. Check the public and fork filters. For a PR, run only the rendering step on the branch. Check that a second render produces the same bytes. Keep the workflow’s own push step out of the review.

Dream can flag an affected index. It does not run a target repository's scripts. Before editing any guide, also check for code that reads its text as input. Treat such a change as a possible behavior change.
