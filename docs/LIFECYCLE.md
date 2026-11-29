# Lifecycle model and evidence

## Statuses

| Status | Meaning | Default severity |
| --- | --- | --- |
| `active` | The captured official source states the model is available | `info` |
| `deprecated` | The source discourages new use; the model may still work | `warning` |
| `scheduled_for_retirement` | A shutdown is announced | `warning`, or `critical` inside `critical_window_days` (30 days) |
| `retired` | The model is shut down | `critical` |
| `unknown` | No verified statement exists | `warning` |

`unknown` is never converted to `active`. Any status listed in
`lifecycle.critical_statuses` is forced to `critical`.

## Evidence state

Independent of the status, each record carries a verification state:

| `source_status` | Meaning | Effect |
| --- | --- | --- |
| `ok` | The record was captured from its source within `freshness_days` (90) | none |
| `stale` | `verified_at` is older than the freshness window | severity raised to at least `warning` |
| `fetch_failed` | The last refresh could not retrieve or parse the source; prior facts kept | severity raised, message says facts were retained |
| `unverified` | No verified statement (e.g. the refreshed document no longer mentions the model) | severity raised, message says so |

`stale` is computed at check time, so a registry snapshot ages visibly without any write.

## Matching policy

1. Normalise the detected ID: trim, lowercase, strip a leading `models/`.
2. Exact match against registry IDs.
3. Explicit alias lookup (`aliases` map, e.g. `gpt-4-0613 → gpt-4`).
4. Otherwise report `unknown` with `match_kind: none`.

Similar IDs (similarity at or above `near_match_ratio`, default 0.9) are listed as
review-only suggestions. They never raise a retirement alert.

Findings grouped by model become one alert that lists every reference. Alerts are sorted
critical → warning → info, then by model ID.

## Severity and CI

`--ci` exits 3 when, according to configuration:

- a critical alert exists (`ci.fail_on_critical`), or
- an alert relies on stale evidence (`ci.fail_on_stale`), or
- an alert has no verified source or an `unknown` status
  (`lifecycle.fail_on_unverified`).

Without `--ci` the same warnings are printed and stored but the exit code stays 0.

## Approved sources and refresh

Only these hosts may be fetched, and only with `--live`:

`developers.openai.com`, `platform.openai.com`, `openai.com`, `docs.anthropic.com`,
`www.anthropic.com`, `anthropic.com`, `ai.google.dev`, `cloud.google.com`,
`deepmind.google`.

`lifecycle refresh` runs in two phases:

1. **Read and parse** every source. A source uses its saved `snapshot_path` when present,
   otherwise the network (if allowed). Failures are collected; records belonging to a
   failed source are marked `fetch_failed` with their previous status, dates and excerpt
   untouched.
2. **Apply** each record's own primary source. A successful statement updates status,
   dates, replacement, excerpt and `verified_at`. A record the document no longer mentions
   becomes `unverified` with facts retained. If another approved source states a different
   status for the same model, the record is flagged `conflict` with a note naming each
   source and status; the primary source still wins so the record stays deterministic.

The refreshed registry is written to `<state-dir>/registry.json` (or `--out`) and used by
later commands automatically, because it takes precedence over the bundled registry.

Source parsers:

- `structured_json`: `{"models": [{"model_id", "status", "announced_at", "shutdown_at", "replacement_id", "excerpt"}]}`.
- `html_keyword`: converts HTML to text (dropping scripts and styles), splits into
  sentences, and evaluates each sentence that mentions a registered model. Sentence-level
  evaluation prevents two models in adjacent sentences from inheriting each other's status.
  Status phrases: “will be retired/shut down/discontinued” → scheduled;
  “retired/shut down/no longer available” → retired; “deprecat…” → deprecated;
  “generally available/still available/active” → active only when it appears in the same,
  non-negated model statement. A date is accepted only when coupled to an explicit retirement
  or shutdown phrase; the first ISO date in the matched
  sentences becomes `shutdown_at`.

## Registry format

```json
{
  "schema_version": 1,
  "registry_id": "modelshift-curated-2026-10",
  "updated_at": "2026-10-21T00:00:00Z",
  "freshness_days": 90,
  "notes": ["..."],
  "records": [
    {
      "model_id": "text-davinci-003",
      "provider": "openai",
      "status": "retired",
      "announced_at": null,
      "shutdown_at": "2024-01-04",
      "replacement_id": "gpt-3.5-turbo-instruct",
      "source_url": "https://developers.openai.com/api/docs/deprecations",
      "source_id": "openai-deprecations",
      "excerpt": "…captured statement…",
      "verified_at": "2026-10-21T00:00:00Z",
      "source_status": "ok",
      "last_attempt_at": null,
      "notes": null,
      "conflict": false,
      "conflict_note": null
    }
  ],
  "aliases": {"gpt-4-0613": "gpt-4"},
  "sources": [
    {
      "source_id": "openai-deprecations",
      "url": "https://developers.openai.com/api/docs/deprecations",
      "title": "OpenAI API deprecations and model shutdowns",
      "publisher": "openai",
      "parser": "html_keyword",
      "snapshot_path": null,
      "retrieved_at": "2026-10-21T00:00:00Z"
    }
  ]
}
```

Validation rules: non-empty `records`; unique normalised model IDs; every alias points at
an existing record; every record needs `source_url` and `verified_at`; a record's
`source_id` should match an entry in `sources` for refresh to reach it.

## Evidence rules

- The bundled registry is a **curated snapshot for demonstration**. Dates that the source
  did not state are `null`, not inferred. Re-verify at the source URL before operational
  use.
- An excerpt is stored beside the URL so a reviewer can see what was captured without a
  network call.
- Refresh never deletes a fact; it only updates status/`verified_at` on success and changes
  the evidence state on failure.
- No LLM is used to decide or explain a lifecycle status. Status comes from registry data
  and, during refresh, from deterministic phrase matching.
