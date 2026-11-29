# Open Decisions

All entries below were resolved for the MVP build. Each row is implemented and tested; the
resolution, rationale and enforcement point are recorded in
[DECISIONS.md](DECISIONS.md). This file is kept as the register's history so the original
questions and their answers stay side by side.

| Decision | Proposed default (pre-build) | Resolution | Status |
| --- | --- | --- | --- |
| Supported detection matrix | Python AST plus a written, fixture-backed set of OpenAI, Anthropic, Gemini and config-key patterns only | Enumerated matrix in `docs/SUPPORTED_PATTERNS.md`, enforced by fixtures + tests | Resolved — D1 |
| Supported input boundaries | `.py`, `.json`, `.yaml`, `.yml`, `.toml`, opt-in `.env.example`; exclude real env files, binaries, vendor/build folders | Implemented with name-based secret skipping and a 2 MB limit | Resolved — D2 |
| Lifecycle evidence model | Versioned local registry with captured excerpts, official URLs, timestamps, stale/fetch-failed states; live refresh deferred | Registry implemented; whitelisted, opt-in live refresh added because failures are required to be visible anyway | Resolved — D3 (with deviation) |
| Lifecycle taxonomy and freshness | `active`, `deprecated`, `scheduled_for_retirement`, `retired`, `unknown`, `unverified`, `stale`; threshold in TRD | Statuses plus evidence states; 90-day freshness; 30-day critical window | Resolved — D4 |
| Alias and matching policy | Exact IDs plus curated aliases; near matches review-only | Normalised exact → alias; ≥ 0.9 similarity as review-only suggestions | Resolved — D5 |
| MVP live inference | Offline stored-output comparison required; defer live adapters | Offline is the demo; three adapters behind `--live` with caps, retries, env keys, warning | Resolved — D6 (verification pending a real key) |
| Test manifest contract | Versioned YAML/JSON with stable case ID, input, baseline/expected value, validators, tags, parameters | Implemented with pydantic validation and a resolved `suite_hash` | Resolved — D7 |
| Baseline and comparison policy | No baseline or suitable validator means `not_comparable`; deterministic validators only | Implemented; `json_valid` added for first-class malformed-JSON results | Resolved — D8 (with addition) |
| Sensitive-data retention and redaction | Synthetic fixtures, local artifacts, explicit retention option, redact likely credentials | Synthetic fixtures; local SQLite/artifacts; redaction before storage; outputs can be suppressed | Resolved — D9 |
| Report contents and artifact policy | Self-contained local JSON and HTML with evidence, per-case failures, metadata, disclaimer | Implemented and tested for self-containment and escaping | Resolved — D10 |
| CLI and CI exit-code policy | Separate commands; non-zero only for configuration errors or configured critical findings | 0/1/2/3/4, with `--ci` gating findings | Resolved — D11 |
| Performance and portability evidence | Measure 1,000-file/15-second target on declared hardware; verify offline on macOS, Windows, Linux | 1.32 s on Windows/Python 3.12 and 1.04 s on macOS/Python 3.15; Linux remains untested | Resolved — D12 (partial portability evidence) |
| MVP sign-off definition | Offline fixture demo with all stated acceptance tests passing | Demo script plus an acceptance-criteria → evidence table | Resolved — D13 |
