# Research record: model API providers

This record holds verified facts about the OpenAI API and the Anthropic API. The provider steps and the pricing step of plan `dream-v1` read it. A fact is verified when you read it in the current official documentation. Write the URL and the date for each fact. Write "unknown" when that is the truth. Do not guess. Do not write a key or an account identifier in this file.

When all sections are complete, add a line `verified-on: YYYY-MM-DD` on its own line below this paragraph. The gate of step `02-research-providers` looks for that line.

Answer each item for **OpenAI** and for **Anthropic**, in two sections with these headings: `## OpenAI` and `## Anthropic`.

- Standard request: endpoint, required headers, API version header, request body fields that the tool needs, response fields for the text, the stop reason and the token usage.
- Structured output: how to require JSON that matches a schema, and the limits of the supported schema subset.
- Batch submit: endpoint or endpoints, the input format (file upload or inline), the field that carries the custom request identifier and its limits, and the maximum requests and bytes for each batch.
- Batch status: endpoint, the list of states, and the meaning of each state.
- Batch results: how to get them, the order guarantee (or none), the shape of a success item and of an error item, and how long results stay available.
- Batch cancel: endpoint, the behavior, and which costs remain.
- Batch expiry: the time limit, and what happens to requests that did not finish.
- Idempotency: is there a way to make a submit request safe to repeat? If not, how can the tool find a batch after an unclear submit failure (for example, a list endpoint with metadata)?
- Rate limits and retry guidance: which status codes are safe to retry.
- Data retention: for standard requests and for batch requests, and the options that change it.
- Models: at least one economy model and one stronger model that support batch and structured output. Give the exact model identifiers.
- Prices: input and output price for each of those models, standard and batch, with the date and the URL. State the batch discount as the documentation states it.

## Decision input

- Does any item above make a standard-library HTTP client (`urllib.request`) not practical for a provider? If yes, say which item and why.
