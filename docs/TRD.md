# Technical requirements document

ModelShift 1.0.0 · MVP implementation of the draft PRD v1.0 (21 October 2026) · Python 3.11+

## 1. Purpose and scope

Deliver a local-first CLI that (a) statically detects supported AI model references, (b)
attaches source-backed lifecycle evidence, (c) compares a candidate model against saved
baselines with deterministic validators, and (d) emits self-contained HTML/JSON reports.
No source rewriting, no hosted service, no automatic pull requests.

## 2. Requirement traceability

| ID | Requirement | State | Where |
| --- | --- | --- | --- |
| FR-01 | Repository scan with include/exclude, no execution | Done | `scanner.scan_repository`, `--include/--exclude`, skip counters |
| FR-02 | Detect SDK patterns, literals, constants, config values with path/line/provider/method/confidence | Done | `scanner.py`, `configfiles.py`, `patterns.py` |
| FR-03 | Lifecycle registry with provider, status, dates, replacement, source URL, excerpt, verified timestamp; failed refresh retains prior record | Done | `lifecycle.Registry`, `sources.refresh_registry`, `data/registry.json` |
| FR-04 | Exact/alias matching, warnings for deprecated/scheduled/retired/unknown, evidence + reviewed date, unknown never active | Done | `lifecycle.evaluate_findings` |
| FR-05 | Store approved official excerpts beside alerts, whitelisted retrieval, visible failure, visible source conflicts | Done | `sources.py`, alert `excerpt`/`source_url`, `conflict` flag |
| FR-06 | Validated case manifest with stable IDs, inputs, baselines, validators and readable per-case errors | Done | `manifest.py`, `tests/test_manifest.py` |
| FR-07 | Explicit live candidate execution, stored success/error per request, no credential logging | Done | `adapters.py`, `runner.run_suite`, `redact.py` |
| FR-08 | Baseline comparison plus exact/contains/regex/required-field/JSON-Schema checks, not-comparable instead of pass | Done | `validators.py`, `compare.py`, `runner._build_result` |
| FR-09 | Self-contained HTML + machine-readable JSON with evidence, inputs/outputs, results, errors, timestamps, configuration | Done | `reporting.py`, `data/report.html.j2`, `storage.py` |
| FR-10 | Separate scan/lifecycle/test/report commands, documented exit codes, testable CI mode | Done | `cli.py`, `docs/CLI.md`, `tests/test_cli.py` |
| FR-11 | Optional semantic judge, clearly separated, disabled by default | Deferred (P1) | Not implemented; deterministic checks only |
| FR-12 | RAG explanation of lifecycle alerts with citations | Deferred (P1) | Registry excerpt + URL serve this role instead |

## 3. Architecture

```
CLI (typer)
 ├── settings        modelshift.yaml, defaults, hashing
 ├── scanner         walk → skip rules → python/config parsers → findings
 ├── lifecycle       registry load → exact/alias match → alerts/severity
 │    └── sources    approved-source read → parse → apply/preserve/conflict
 ├── manifest        validate → resolve paths/schemas → suite hash
 ├── runner          output source (replay | adapter) → validators → results
 │    ├── validators exact/contains/regex/required_fields/json_valid/json_schema
 │    └── compare   JSON structural diff, text diff, baseline match
 ├── reporting       payload merge → Jinja HTML + JSON
 └── storage         SQLite records (scan, run, artifact, registry snapshot)
```

Data flow: `scan` produces findings → `lifecycle check` adds alerts and stores a scan
payload → `test` stores a run payload → `report` merges the latest of each and renders.
Every stage is independently runnable and stored, so a report can be regenerated offline.

## 4. Data model

`DependencyFinding` — path, line, column, provider, model_id, value, key, detection_type,
method, confidence, review_state, snippet (redacted).

`LifecycleRecord` — model_id, provider, status, announced_at, shutdown_at,
replacement_id, source_url, source_id, excerpt, verified_at, source_status,
last_attempt_at, notes, conflict, conflict_note.

`LifecycleAlert` — model_id, provider, status, severity, message, dates,
days_until_shutdown, replacement, source URL/id, excerpt, verified_at, source_status,
conflict, match_kind, findings, review_candidates.

`TestCase` / `ResolvedCase` — case_id, input or messages, parameters, baseline,
candidate_output, validators, tags; resolved copies carry baseline text and validated
schemas.

`CaseResult` — case_id, status, validator results, failure_class, baseline availability,
outputs, diff, latency, error_code, message.

`EvaluationRun` — run_id, suite id/hash, mode, incumbent/candidate, parameters, timestamps,
request_count, cost estimate, status, cases, summary, notes.

`ScanResult` — scan_id, repo path, timestamps, tool version, config hash, findings, alerts,
stats, skipped reasons/examples, unsupported files, notices.

`ReportArtifact` — artifact_id, created_at, html/json paths, scan/run IDs, config hash,
tool version.

## 5. Detection design

- Python: `ast` for semantic positions (keyword arguments, positional constructors,
  assignments, dict literals, parameter defaults) and `tokenize` for model-context string
  literals the AST passes did not claim. Comments and docstrings are excluded.
- Configuration: standard parsers; line numbers located by key scan.
- Provider inference: call target → tracked client binding → model pattern.
- Uncertainty is explicit: `confirmed` for pattern-verified IDs, `review_candidate` for
  plausible non-pattern values, `unresolved` for dynamic expressions with no guessed ID.
- Matrix and false-positive policy: `docs/SUPPORTED_PATTERNS.md`.

## 6. Lifecycle design

See `docs/LIFECYCLE.md`. Key technical decisions: one authoritative record per model ID
(exact/alias only); freshness computed at check time; refresh in two phases (parse all,
then apply) so failures and conflicts are visible without destroying facts; approved
hosts only; deterministic phrase matching, no LLM.

## 7. Migration testing design

- Manifest validated by pydantic with discriminated validator unions; unknown keys are
  errors; regexes compiled and JSON Schemas checked at load time; referenced files must
  exist; suite hash covers resolved content.
- Offline mode compares saved outputs; live mode uses one adapter selected explicitly.
- Request cap counts calls, not retries; retries are bounded (max 2) for timeouts and
  408/425/429/5xx; every outcome is stored with latency and error code.
- Case status: `passed`, `failed`, `not_comparable`, `error`; failure classes are stable
  identifiers (`content_mismatch`, `missing_required_field`, `malformed_json`,
  `schema_violation`, `baseline_mismatch`, transport classes).
- No baseline and no validator → not comparable, never passed.

## 8. Reporting design

Payload merge (scan, run) → truncation (`report.max_output_chars`) → optional output
suppression → redaction → Jinja render with autoescaping. The HTML has inline CSS, no
scripts, no external assets, and prints cleanly. JSON mirrors the payload so results can be
diffed in CI. Artifacts are recorded in SQLite with their paths and source IDs.

## 9. CLI and exit codes

See `docs/CLI.md`. Codes: 0 success, 1 internal, 2 usage/config, 3 lifecycle under `--ci`,
4 regression under `--ci`. Non-CI runs always exit 0 so adoption is non-breaking.

## 10. Security and privacy

- Static analysis only; no import, execution or shell invocation of target content.
- Secret-bearing files skipped by name and never decoded; 2 MB file limit.
- Credentials from environment only; never logged or stored; `redact.py` applied to
  snippets, outputs, errors, excerpts, and report payloads.
- Network calls: only `test --live`, and only `lifecycle refresh --live` to whitelisted
  official hosts. Both are explicit flags.
- Local state is a single SQLite file plus optional registry JSON; no outbound telemetry.

## 11. Performance and portability

- Target: 1,000-file scan under 15 s. Measured 1.32 s on Windows, Python 3.12, using the
  generated 1,000-file fixture in `tests/test_performance.py` (the test prints the number
  and asserts the bound).
- Dependencies are pure Python (typer, pydantic, PyYAML, Jinja2, jsonschema, httpx); no
  native build step. Windows/Python 3.12 was previously verified; release checks also ran
  on macOS/Python 3.15. Linux remains untested.

## 12. Test strategy and results

156 tests, all passing (`pytest -q`):

| Layer | File | Covers |
| --- | --- | --- |
| Scanner | `test_scanner.py` | fixture ground truth, negatives, exclusions, secrets, dynamic refs, token pass, syntax errors, include/exclude, no execution, redaction |
| Config parsers | `test_config_scanning.py` | JSON/YAML/TOML/env-example detection, line numbers, placeholders, provider inference, invalid documents |
| Lifecycle | `test_lifecycle.py` | exact/alias, unknown, scheduled windows, stale, grouping/sorting, registry validation, round-trip |
| Sources | `test_refresh.py`, `test_conflicts.py` | whitelist, HTML/structured parsing, update, retention on failure, unverified, conflicts |
| Manifest | `test_manifest.py` | valid/invalid manifests, duplicates, missing files, bad regex/schema, JSON manifests, unknown keys |
| Validators | `test_validators.py` | every validator, JSON extraction, failure class precedence |
| Runner | `test_runner.py` | offline classification, not comparable, recorded errors, live wiring, request cap, redaction |
| Adapters | `test_adapters.py` | OpenAI/Anthropic/Gemini request shapes, extraction, retry, rate limit, timeout, redacted errors, key precedence |
| Reporting | `test_reporting.py` | content, escaping, self-containment, truncation, output suppression, redaction, scan-only/run-only |
| Storage | `test_storage.py` | round-trip, latest, artifacts, snapshots, persistence |
| Settings | `test_settings.py` | defaults, documented example config, discovery order, invalid keys and values, hashing |
| CLI | `test_cli.py` | commands, formats, exit codes 0/2/3/4, missing state, live credential check |
| Security | `test_redact.py` | credential shapes, passthrough, nested structures |
| Performance | `test_performance.py` | 1,000 files under 15 s |

Fixture strategy: `fixtures/sample-project` is the detection ground truth
(`fixtures/sample-project-expected.json`), `fixtures/registries` provides a synthetic
registry with working, missing and malformed sources, and `fixtures/suites` provides a
migration suite with deliberate regressions plus an all-passing suite for exit-code tests.

## 13. Known limitations and deferred work

- P1 not implemented: LLM-as-judge signal, RAG explanations, additional adapters
  (Azure-native, Bedrock, Vertex), additional languages, hosted dashboard.
- Live adapters were not exercised against real provider accounts; request shapes are
  covered by mocked-HTTP tests.
- Provider pricing is not modelled (no cost estimate).
- Cross-source conflict detection compares only sources present in the registry's
  `sources` list; a registry with one source per model cannot observe a disagreement.
- Structured config line numbers are best-effort.
- Windows/Python 3.12 was previously run; release-preparation checks also ran on
  macOS/Python 3.15. Linux was not exercised.

## 14. Failure handling summary

| Failure | Behaviour |
| --- | --- |
| Missing/unreadable scan target | exit 2, message |
| Unparsable Python file | notice, token pass still runs |
| Invalid config document | notice, file not scanned, run continues |
| Invalid manifest / regex / schema / missing file | exit 2 with case and field |
| Registry invalid | exit 2 with record detail |
| Source fetch or parse failure | record marked `fetch_failed`, prior facts retained, exit 0 |
| Provider timeout/429/error | case `error` with error code, retries bounded, run continues |
| Request cap reached | remaining cases `request_cap_reached`, run marked failed |
| Nothing stored for `report` | exit 2 with next-step hint |
