# Migration suite manifest

A suite is a YAML (`.yaml`/`.yml`) or JSON document validated before anything runs. Errors
name the offending case and field, for example:

```
invalid suite manifest fixtures/suites/invalid-suite.yaml:
  - case[0]: case_id: Field required
```

## Top level

| Field | Required | Meaning |
| --- | --- | --- |
| `suite_version` | no (default `1`) | Manifest schema version. |
| `suite_id` | yes | Stable identifier, recorded in the report. |
| `description` | no | Free text. |
| `defaults.parameters` | no | Request parameters merged into every case (case values win). |
| `cases` | yes, at least one | List of cases. Unknown keys are rejected. |

The manifest's resolved content (including baseline text and schemas) is hashed into
`suite_hash`, which the report records so a result can be tied to its exact inputs.

## Case

| Field | Required | Meaning |
| --- | --- | --- |
| `case_id` | yes | Stable, unique ID. Appears in every result. |
| `input` | one of `input`/`messages` | Single user message. |
| `messages` | one of `input`/`messages` | `[{role: system|user|assistant, content: ...}]`. |
| `description` | no | Free text. |
| `parameters` | no | Per-case request parameters (`temperature`, `max_tokens`, …). |
| `baseline` | no | `{path: ...}` or `{text: ...}` saved incumbent output. |
| `expected_output` | no | Shorthand for a baseline given as an expected value. |
| `candidate_output` | no | Saved candidate response for offline replay (`{path}` or `{text}`). |
| `validators` | required unless a baseline or `expected_output` exists | See below. |
| `tags` | no | Free-form labels recorded in the report. |

If `baseline`/`expected_output`/`candidate_output` use `path`, the path is resolved
relative to the manifest directory and must exist. `expected_output` and `baseline` are the
same field for comparison purposes.

## Validators

All validators are deterministic and inspect only the candidate output text.

| `type` | Options | Fails when |
| --- | --- | --- |
| `exact` | `expected` (required), `case_sensitive` (default true), `normalize_whitespace` (default false) | The output is not equal to the expected string. |
| `contains` | `value` (required), `case_sensitive` (default true) | The value does not occur. |
| `regex` | `pattern` (required), `flags` (`IGNORECASE`, `MULTILINE`, `DOTALL`) | No match. Patterns are compiled at load time; an invalid pattern is a manifest error. |
| `required_fields` | `fields` (required, dotted paths such as `meta.owner`), `allow_empty_string` (default false) | A field is missing, `null`, or an empty/blank string. |
| `json_valid` | `allow_code_fence` (default true) | The output is not valid JSON (prose, truncated JSON, empty output). |
| `json_schema` | `schema_path` or `schema` (exactly one), `allow_code_fence` (default true) | The output does not parse, or violates the schema (Draft 2020-12). |

`allow_code_fence` unwraps a single Markdown ```` ```json ```` block before parsing.

When a case has a saved baseline, an automatic `baseline_match` check is added: JSON
outputs are compared structurally, text outputs by normalised exact match. A unified diff
(and, for JSON, a list of changed paths) is attached to the result.

## Comparability

A case is **not comparable** — never passed — when:

- no candidate output was recorded and no live call produced one, or
- no validator and no baseline are available for the case.

Manifest validation prevents the second case at load time, so a run with no saved outputs
reports `not_comparable` for every case that has no `candidate_output`.

## Failure classes

| Class | Meaning |
| --- | --- |
| `content_mismatch` | `exact`, `contains` or `regex` failed |
| `missing_required_field` | a required field is missing, null or empty |
| `malformed_json` | JSON was required but the output was prose, truncated or empty |
| `schema_violation` | parsed JSON violated the schema |
| `baseline_mismatch` | output differs from the saved baseline |
| `provider_error`, `timeout`, `rate_limited`, `request_cap_reached` | transport outcomes |
| `not_comparable` | nothing could be evaluated |
| `validator_error` | a validator raised unexpectedly (also reported as an error result) |

## Saved candidate outputs

`--outputs FILE` takes a JSON object keyed by `case_id`. A value is either a string or an
object `{text}` / `{path}` / `{error}`:

```json
{
  "ticket-001": "{\"category\": \"billing\"}",
  "ticket-002": {"text": "MIGRATION_OK"},
  "ticket-003": {"error": "provider rate limit (HTTP 429)"}
}
```

A per-case `candidate_output` in the manifest takes precedence over the file. An `error`
entry produces a case with status `error` and `failure_class: recorded_error`.

## Complete example

See [`fixtures/suites/valid-suite.yaml`](../fixtures/suites/valid-suite.yaml) with
`fixtures/suites/schemas/`, `fixtures/suites/baselines/` and
`fixtures/suites/candidate-outputs.json` for a suite covering a pass, a missing field, a
changed baseline, a malformed JSON response and a not-comparable case.

```yaml
suite_version: 1
suite_id: ticket-classification
defaults:
  parameters:
    temperature: 0
    max_tokens: 256
cases:
  - case_id: classify-billing
    input: "Classify: I was charged twice."
    baseline:
      path: baselines/classify-billing.json
    validators:
      - type: json_schema
        schema_path: schemas/ticket.schema.json
      - type: required_fields
        fields: [category, priority, summary]
    tags: [classification]
```

## Live parameters

`defaults.parameters` and per-case `parameters` are sent to the adapter:

- OpenAI-compatible: everything except `model`, `messages`, `stream`.
- Anthropic: everything except `model`, `messages`, `system`, `max_tokens`, `stream`;
  `max_tokens` defaults to 1024 because the API requires it.
- Gemini: `temperature`, `top_p`, `top_k`, `stop_sequences` plus `maxOutputTokens` from
  `max_tokens`.

Provider pricing is not modelled, so runs record `request_count` and latency but no cost
estimate.
