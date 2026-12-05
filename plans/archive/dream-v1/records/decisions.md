# Owner decisions for plan dream-v1

The owner answers each question. Write the answer after `answer:` on the same line. Each question has a recommendation. When all answers are present, add a line `approved-on: YYYY-MM-DD` at the end of the file. The gate of step `03-owner-decisions` looks for that line and for empty answers. Do not write a key or an account identifier.

Step `02-research-providers` must be complete first: the model and price facts are in `docs/research/providers.md`.

## 1. Default provider

Which provider does the sample configuration use: `openai` or `anthropic`? The provider does not depend on the agent that starts the dream.

Recommendation: the provider for which you already have an API account with billing.

answer: anthropic (the owner stated on 2026-12-02 that the Claude API has the budget for batch work)

## 2. Models

Which exact model identifier for extraction (economy) and which for consolidation (stronger)? Choose from the models in the research record that support batch and structured output.

Recommendation: `claude-haiku-5-5` for extraction and `claude-sonnet-5-5` for consolidation (the least expensive model, and one level above it). Change it after the pilot.

answer: I agree with the recommendation. Value: `claude-haiku-5-5` for extraction, `claude-sonnet-5-5` for consolidation.

## 3. Cost ceiling

What is the default `max_cost_usd` for one dream?

Recommendation: 2.00, as in the requirements. The tool stops before it exceeds the ceiling.

answer: I agree with the recommendation. Value: 2.00.

## 4. Critique phase

Is the optional critique phase on or off in the sample configuration? It adds cost and can remove unsupported claims.

Recommendation: off for the first pilot, then compare.

answer: I agree with the recommendation. Value: off.

## 5. Authorization default for transcripts

When the user authorizes a repository, are session transcripts sent by default, or only with `--allow-transcripts`?

Recommendation: only with `--allow-transcripts`. Transcripts can hold more sensitive text than memory files.

answer: I agree with the recommendation. Value: only with `--allow-transcripts`.

## 6. Local retention

After how many days can `dream purge` delete the artifacts of a finished run by default?

Recommendation: 30.

answer: I agree with the recommendation. Value: 30.

## 7. Work repositories

Does this version permit the classification `work`, or does it refuse it until an organization approval is recorded?

Recommendation: refuse `work` in this version. Use personal and public repositories for the pilot.

answer: I agree with the recommendation. Value: refuse `work` in this version.

## 8. Repository kickoff

The 2026-12-04 kickoff pilot added a third skill, `dream-kickoff`. The coding agent audits the current repository directly and can propose fixes in a draft PR. This skill is separate from the two memory workflows and does not call the Dream provider. Git trailers, PR markers and a local record for clean audits prevent repeat audits on unchanged trees.

approved-on: 2026-12-02
