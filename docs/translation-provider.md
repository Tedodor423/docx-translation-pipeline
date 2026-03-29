# Translation Provider Layer

This stage converts translation-ready context packages into auditable provider request batches and validates strict JSON translation output.

## Current Scope

- Builds deterministic `TranslationRequest` payloads from context bundles
- Renders stable system and user prompts for JSON-only translation
- Supports:
  - dry-run mode
  - local static-response transport from configured files
  - a live OpenAI-compatible chat-completions transport
- Validates:
  - JSON syntax
  - response schema
  - expected segment IDs per batch
  - placeholder-token preservation
  - provider-reported terminology IDs
- Records retries and validation failures instead of silently fixing them

It does **not** implement every possible backend. The current live transport supports an OpenAI-compatible HTTP API shape at a configurable base URL and endpoint path. Reinsertion and post-translation QA are handled by later stages.

## Prompt Shape

System prompt template:

```text
You translate highly technical railway documentation from Czech to Bulgarian.
Return only strict JSON.
Do not emit markdown, code fences, explanations, or extra keys.
...
```

User prompt template:

```text
Translate the following batch.

Output JSON shape:
{compact JSON schema}

Batch payload JSON:
{stable JSON request payload}
```

## Expected Provider JSON

```json
{
  "items": [
    {
      "segment_id": "segment-123",
      "translation": "Преведен текст {{FIELD_END_0001}}",
      "preserved_tokens": ["{{FIELD_END_0001}}"],
      "applied_terminology_entry_ids": ["term-1"],
      "issues": [],
      "needs_review": false
    }
  ]
}
```

## Determinism Notes

Prompts stay deterministic by:

- preserving segment order from the context bundle
- batching in fixed-size slices
- deriving `request_id` and `batch_id` from stable hashes
- rendering request payload JSON with sorted keys
- using fixed prompt templates
- avoiding timestamps or run-specific values in prompt content

Deterministic prompts reduce audit noise and make malformed-output retries easier to compare.

## Validation Rules

The parser accepts only strict JSON. It does not strip code fences or attempt hidden cleanup. When a response is malformed:

- the batch is retried up to `max_retries`
- every attempt is logged in `attempts.jsonl`
- exhausted batches produce review-flagged result items with explicit error issues

Per-segment validation currently checks:

- non-empty translation text
- exact placeholder-token preservation in both sequence and content
- agreement between `preserved_tokens` and the actual translated text
- terminology entry IDs referenced by the provider are known for that segment
- provider-claimed terminology targets appear in the translation when claimed

## Supported Config Fields

Example:

```toml
[provider]
kind = "llm_json"
dry_run = true
batch_size = 20
max_retries = 2
transport = "unconfigured"
model_name = "generic-json-llm"
```

Static-response validation example:

```toml
[provider]
kind = "llm_json"
dry_run = false
transport = "static_responses"
response_files = ["fixtures/response1.json", "fixtures/response2.json"]
```

`response_files` are consumed in call order, so they can model retries across batches.

Live transport example:

```toml
[provider]
kind = "llm_json"
dry_run = false
transport = "openai_compatible"
model_name = "replace-with-your-model"
api_base_url = "https://api.openai.com/v1"
endpoint_path = "/chat/completions"
api_key_env_var = "OPENAI_API_KEY"
timeout_seconds = 120.0
batch_size = 20
max_retries = 2
temperature = 0.0

[provider.options]
use_json_mode = true
```

### Live Transport Field Notes

- `transport`
  - use `"openai_compatible"` for the live HTTP transport
- `model_name`
  - required for live transport
- `api_base_url`
  - base URL for the API, for example `https://api.openai.com/v1`
  - if omitted, the transport falls back to `OPENAI_BASE_URL`, then to `https://api.openai.com/v1`
- `endpoint_path`
  - defaults to `/chat/completions`
- `api_key_env_var`
  - environment variable used to resolve the API key
  - defaults to `OPENAI_API_KEY`
- `api_key`
  - also supported directly in config, but not recommended
  - prefer environment variables so secrets do not live in normal config files
- `timeout_seconds`
  - per-request HTTP timeout
- `max_retries`
  - provider-level retries for malformed JSON and transport failures
- `provider.options.use_json_mode`
  - when true, the transport sends `response_format = {"type": "json_object"}`
- `provider.options.extra_headers`
  - optional extra HTTP headers
- `provider.options.organization`
  - optional `OpenAI-Organization` header
- `provider.options.project`
  - optional `OpenAI-Project` header
- `provider.options.max_tokens`, `max_completion_tokens`, `top_p`, `frequency_penalty`, `presence_penalty`, `seed`
  - optional request fields passed through to the backend

### Error Behavior

- malformed provider JSON is not silently repaired
- transport timeouts and network failures are recorded as failed attempts
- non-retriable configuration failures stop retrying immediately
- HTTP `408`, `409`, `429`, and `5xx` responses are treated as retriable transport errors
- HTTP `4xx` configuration or auth failures are surfaced explicitly and are not treated as retriable

### Minimal Runnable Example

With an existing payload bundle:

```bash
export OPENAI_API_KEY="your-key"
python -m docx_translation_pipeline translate-segments payloads.json \
  --out translations.json \
  --provider-kind llm_json \
  --transport openai_compatible \
  --model replace-with-your-model \
  --api-base-url https://api.openai.com/v1 \
  --endpoint-path /chat/completions \
  --api-key-env-var OPENAI_API_KEY \
  --timeout-seconds 120
```

This command still uses the existing strict parser and token validation. If the backend returns malformed JSON or loses placeholders, the result is recorded as explicit failures rather than silently repaired.
