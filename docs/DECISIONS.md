# Decision log

Every open decision from the pre-implementation register is resolved here for the MVP.
Each entry records the decision, why it was taken, where it is enforced, and what would
change it.

## D1 — Supported detection matrix

**Decision:** Python `ast` plus `tokenize`, JSON/YAML/TOML parsers, and example-env line
parsing, restricted to the enumerated pattern matrix in `docs/SUPPORTED_PATTERNS.md`.
Model IDs must match a provider-anchored pattern; values in model-ish positions that do not
are review candidates with `model_id: null`.

**Why:** the PRD audit called "known provider patterns" untestable. A written matrix with
one positive and one negative fixture per pattern makes coverage and false positives
reviewable.

**Enforced by:** `patterns.py`, `scanner.py`; `fixtures/sample-project` +
`fixtures/sample-project-expected.json`; `tests/test_scanner.py`.

**Revisit if:** new SDK shapes are needed; each addition requires a fixture and a test.

## D2 — Supported input boundaries

**Decision:** `.py`, `.json`, `.yaml`/`.yml`, `.toml`, and explicitly named example env
files. Exclude VCS, virtual environments, vendored dependencies, build output, and every
secret-bearing file name before decoding. 2 MB per-file limit, no symlink following.

**Why:** matches the PRD scope while making the secret-safety model concrete (skip, not
redact-after-read).

**Enforced by:** `scanner.EXCLUDED_DIR_NAMES`, `_is_secret_file`, `kind_for_filename`,
`tests/test_scanner.py::test_secret_and_vendor_files_are_never_read`.

## D3 — Lifecycle evidence model

**Decision:** a versioned local registry with captured excerpts, official URLs and
verification timestamps. Refresh is supported from saved snapshots when supplied by a
custom registry and, behind
`--live`, from whitelisted official hosts. No LLM, no scraping of arbitrary sites.

**Why:** the PRD simultaneously required retrieval and a local registry; a curated registry
with an optional, whitelisted refresh satisfies both without making CI depend on provider
sites.

**Deviation:** live refresh was implemented rather than deferred, because it is small,
opt-in, host-whitelisted, and its failures are required to be visible anyway. It is not
covered by a live network test.

**Enforced by:** `lifecycle.Registry`, `sources.refresh_registry`, `data/registry.json`,
`tests/test_refresh.py`, `tests/test_conflicts.py`.

## D4 — Lifecycle taxonomy and freshness

**Decision:** `active`, `deprecated`, `scheduled_for_retirement`, `retired`, `unknown`
plus the evidence states `ok`, `stale`, `fetch_failed`, `unverified`. Freshness window 90
days. `retired` is critical; a scheduled retirement inside 30 days is critical; anything
relying on stale/failed/unverified evidence is at least a warning.

**Why:** separates "what the provider says" from "how much we trust the record", so the
report can show a stale `active` without pretending it is fresh.

**Enforced by:** `models.LifecycleStatus`, `SourceStatus`, `lifecycle._severity_for`,
`settings.LifecycleSettings`; `tests/test_lifecycle.py`.

## D5 — Alias and matching policy

**Decision:** normalise (trim/lowercase/strip `models/`), then exact ID, then curated
alias. Similar strings at ≥ 0.9 similarity are review-only suggestions; they never raise an
alert.

**Why:** a near match must not produce a definitive retirement warning. The threshold is
configurable because tuning is corpus-dependent.

**Enforced by:** `lifecycle.Registry.lookup`, `near_matches`,
`tests/test_lifecycle.py::test_near_matches_are_review_only`.

## D6 — Live inference scope

**Decision:** offline replay is the required path and the demo. Live execution exists for
OpenAI-compatible, Anthropic and Gemini endpoints behind `--live`, requires an environment
key, caps requests, bounds retries, and warns before sending inputs. Semantic judging is
not implemented.

**Why:** the audit recommended making the sign-off demo fully offline. Live adapters are
still useful for the "run the same cases against a candidate" requirement, so they are
implemented but never implicit.

**Enforced by:** `adapters.py`, `runner.run_suite`, `docs/CLI.md`;
`tests/test_runner.py` uses a fake adapter and `tests/test_cli.py` proves the missing-key
exit.

**Status of verification:** request shapes, extraction, retry, rate-limit, timeout and
redacted-error behaviour are tested against mocked HTTP (`tests/test_adapters.py`); no real
provider account was used in this build. Treat live mode as unverified until the team runs
it once with their own key.

## D7 — Test manifest contract

**Decision:** YAML or JSON `suite_version: 1` document validated by pydantic with
discriminated validator unions, unique case IDs, references resolved relative to the
manifest, regexes compiled and JSON Schemas checked at load time. Unknown fields are
errors. The resolved suite is hashed into `suite_hash`.

**Why:** makes "validated before running" real and gives each run a reproducible identity.

**Enforced by:** `manifest.py`, `docs/MANIFEST.md`, `tests/test_manifest.py`.

## D8 — Baseline and comparison policy

**Decision:** baseline comparison is automatic when a baseline exists (structural for JSON,
normalised text otherwise). Validators are `exact`, `contains`, `regex`,
`required_fields`, `json_valid`, `json_schema`. No baseline and no validator, or no
candidate output, means `not_comparable`.

**Deviation:** `json_valid` was added to the PRD's five validators so that "malformed
JSON" is a first-class, readable failure rather than a side effect of a schema check. It
is deterministic and cheap.

**Enforced by:** `validators.py`, `compare.py`, `runner._build_result`,
`tests/test_validators.py`, `tests/test_runner.py`.

## D9 — Sensitive-data retention and redaction

**Decision:** all artifacts stay local (SQLite plus user-chosen HTML/JSON paths). Fixtures
are synthetic. Common credential shapes are redacted from snippets, outputs, errors,
excerpts and report payloads. Output inclusion and truncation are configurable; snippets
and outputs can be suppressed entirely.

**Why:** reports are the highest-risk artifact; redaction must happen before storage and
rendering, not only at display time.

**Enforced by:** `redact.py`, `reporting.build_report_payload`,
`tests/test_redact.py`, `tests/test_reporting.py::test_secrets_are_redacted_even_in_injected_fields`.

## D10 — Report contents and artifact policy

**Decision:** one self-contained HTML file (inline CSS, no scripts, no external assets,
autoescaped) and one JSON payload with the same data. Both carry scan summary, inventory,
alerts with URLs and excerpts, unresolved references, run metadata, per-case results,
diffs, notices, limitations and the non-equivalence disclaimer.

**Enforced by:** `reporting.py`, `data/report.html.j2`,
`tests/test_reporting.py::test_html_is_self_contained`.

## D11 — CLI and CI exit-code policy

**Decision:** separate `scan`, `lifecycle check`, `lifecycle refresh`, `test` and `report`
commands. Exit 0 on success, 1 internal, 2 usage/configuration/manifest/registry, 3
critical lifecycle under `--ci`, 4 regression under `--ci`. Without `--ci`, findings never
change the exit code.

**Why:** adoption must not break existing pipelines; automation opts in explicitly.

**Enforced by:** `exit_codes.py`, `cli.py`, `docs/CLI.md`, `tests/test_cli.py`.

## D12 — Performance and portability evidence

**Decision:** report measured numbers, not targets. The 1,000-file scan target (15 s) is
asserted and printed by `tests/test_performance.py`; measured 1.32 s on Windows/Python 3.12
for this build. macOS/Linux are expected to work (pure-Python dependencies, pathlib,
portable SQLite) but were not exercised here.

**Enforced by:** `tests/test_performance.py`; this limitation is repeated in the README.

## D13 — MVP sign-off definition

**Decision:** the MVP is accepted when an offline fixture demo runs scan → evidence-backed
alert → saved-baseline validation → HTML/JSON report, with the acceptance tests below
passing.

| PRD §5.1 acceptance criterion | Evidence |
| --- | --- |
| Fresh install scans the example repository with one documented command | README Quickstart; `modelshift scan fixtures/sample-project` |
| Fixture suite has positive and negative examples; detection and line locations match ground truth | `fixtures/sample-project-expected.json`, `tests/test_scanner.py` |
| Lifecycle fixture produces the correct warning with official URL and verified timestamp; unknown is not active | `tests/test_lifecycle.py`, `tests/test_refresh.py` |
| Source-fetch failure preserves prior facts and is visible as stale/failed | `tests/test_refresh.py::test_refresh_updates_facts_and_preserves_failures` |
| Sample suite compares a candidate against a saved baseline and identifies JSON/required-field regressions | `tests/test_runner.py`, demo `run.json` |
| Missing baseline/expected values produce not comparable, not pass | `tests/test_runner.py::test_missing_outputs_make_cases_not_comparable` |
| HTML and JSON can be generated offline and include per-case issues, evidence and metadata | `tests/test_reporting.py`, `examples/recorded-run/` |
| Unit tests cover scanner, registry matching, manifest validation, validators, exit codes and error handling | 155 tests across 16 files |
| No secrets in a fixture report; offline demo needs no credentials | `tests/test_redact.py`, `tests/test_reporting.py`, demo |

## Deferred decisions (out of MVP scope)

Semantic-judge provider and budget, RAG index/embeddings, additional adapters and
languages, report access control, hosted dashboard, and automated source-drift monitoring.
None blocks the MVP path above.
