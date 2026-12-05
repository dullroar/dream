# Live provider smoke tests

approved-on: 2026-12-04
budget-usd: 6.00

The owner approved a USD 6.00 combined ceiling for two smoke tests and one pilot. Each run had a USD 2.00 ceiling and automatic retries were off. The owner requested standard API requests only. Both tests used the same synthetic demo inputs, including synthetic agent transcripts. Each key was read from the local keyring in the provider process and was not logged.

| Provider | Mode | Models (extract, stronger tier) | Dry-run estimate (USD) | Run estimate (USD) | Usage cost (USD) | Result |
| --- | --- | --- | ---: | ---: | ---: | --- |
| Anthropic | Standard | `claude-haiku-5-5`, `claude-sonnet-5-5` | 0.8143 | 0.306421 | 0.025336 | 15 requests. Ready for review. One recommendation. |
| OpenAI | Standard | `gpt-5.6-luna`, `gpt-5.6-terra` | 0.9612 | 0.323756 | 0.024197 | 14 requests. Ready for review. Two recommendations. |
| Anthropic | Batch | Not tested | — | — | — | Out of scope for the owner-requested real-time run. |
| OpenAI | Batch | Not tested | — | — | — | Out of scope for the owner-requested real-time run. |

The usage costs use the providers' returned token counts and the local price table. They are not invoice amounts.

## Observations

- Both providers returned results that the tool parsed and validated for the configured standard requests. The Anthropic result identified stale guidance. The OpenAI results suggested automation and promotion. None of the three actions was an applicable patch. The fake provider's six planted cases are not a measure of live model recall.
- The standalone `dream review` command did not work at first for either run. The standard runner reached `ready_for_review` without saving `validation.json`. The operator ran the same validator and review writer on the saved results, with no API requests. The validator counts matched both live runs. The standalone review then worked. This was a recovery of run artifacts, not a product fix.
- No difference from the standard request and response behavior in [the provider research](../research/providers.md) was observed for successful calls. These tests did not isolate Anthropic thinking-token counts or test ambiguous submission, batch listing or cancellation.
