# Billing and data retention

Read this document before you get an API key and before you authorize a repository.

## Billing

- **API use is billed separately from an agent subscription.** A Claude, ChatGPT or GitHub Copilot subscription does not pay for the tool. The tool calls the provider API with your API key. The provider bills that API account.
- **The batch price.** `dream` (the same as `dream submit`) uses the Batch API. Both providers list batch prices at 50 percent of the standard prices for input and output tokens. `dream-now` uses standard requests at the full price.
- The tool estimates the cost from its price table `src/dream/data/pricing.toml`. Each model in the table has the date and the source of its prices. Prices change, so an estimate can be out of date. To use other prices, put your own `pricing.toml` in the configuration directory. It replaces the full table.

Prices per one million tokens in the built-in table (2026-12-02):

| Model | Batch input | Batch output | Standard input | Standard output |
| --- | --- | --- | --- | --- |
| `claude-haiku-5-5` (up to 100,000 input tokens in a request) | 0.05 | 0.25 | 0.10 | 0.50 |
| `claude-sonnet-5-5` | 1.00 | 5.00 | 2.00 | 10.00 |

## The cost ceiling

- `budget.max_cost_usd` is the cost ceiling of one dream. The default is 2.00 US dollars. `--max-cost-usd USD` sets it for one call. A repository file can only make it smaller.
- The tool estimates the cost before it sends a request. It stops before it exceeds the ceiling.
- The tool never changes from batch requests to standard requests. Thus a slow batch never becomes a more expensive call.
- When nothing changed since the last dream, the tool sends nothing (`budget.skip_unchanged`). An unchanged repository costs nothing.

## What the tool sends

The tool sends data of one repository only, and only after `dream authorize` for that clone and that provider. It sends:

- Text from the sources that are on in the configuration: the memory folder, the Git history, the instruction files, the skills and the agent memories of the repository.
- The session transcripts of the agents, only when the authorization has `--allow-transcripts`.
- The fixed prompts and output schemas of the tool.

Before it sends text, the tool removes secret-like values and restricted files. It never sends data of another repository. `dream authorize --dry-run` shows the sources before you authorize.

## What the tool stores

All local data is in the state directory, outside each repository (see [configuration.md](./configuration.md)):

- The state database: runs, phases, requests, decisions, watermarks and cost rows. It has no raw content.
- One directory for each run, `runs/<run id>/`: the prepared chunks, the run manifest, the batch ledger, the validation result, the report (`report.md`), the action manifest (`actions.json`), the patch (`proposed.patch`) and, after an apply, the backup of the old files.

The provider stores data too. Neither batch API is eligible for zero data retention:

- Anthropic: batch results stay available for 29 days after the batch was created.
- OpenAI: batch input and output files stay until they are deleted. By default the output files expire after 30 days.

## What the tool deletes

- `dream purge` deletes the run directories of finished runs that are older than `retention.artifact_days` (default 30). `--older-than-days DAYS` gives another limit. `--all` acts on all repositories. `--dry-run` lists the directories and deletes nothing.
- Nothing calls `purge` automatically.
- `purge` deletes local files only. The rows in the state database stay, because they are small and have no raw content. A run that waits for your review is kept.
- The tool does not delete data at the provider. That data follows the retention rules of the provider.

## Cancel does not delete data

`dream cancel` asks the provider to cancel the open batches of a run. Then it reports the real outcome.

- A cancel does not delete data at the provider. The data that the tool sent stays there under the retention rules of the provider.
- Requests that finished before the cancel are billed. Cost that already accrued remains.

## Work repositories

Before you authorize a work repository, get the approval of your organization. Many organizations do not permit their code or their text to go to an outside API with a personal account.

This version does not record an organization approval. The owner decision for this version is: do not use `--classification work`. Use personal and public repositories only.
