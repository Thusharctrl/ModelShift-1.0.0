# ModelShift

**Find the AI models a codebase depends on, see when they are being retired, and test a
replacement before you ship it.**

ModelShift is a local-first Python CLI. It statically scans a repository for AI model
identifiers, matches them against a versioned lifecycle registry that cites official
provider notices, and regression-tests a candidate model against saved baselines with
deterministic validators. Everything is reported in a self-contained HTML file and a
machine-readable JSON summary.

Status: **MVP implemented and tested** (offline-first). Live provider adapters exist but
have not been exercised against real provider accounts in this build. See
[Limitations](#limitations).

---

## Why

Two maintenance risks hit applications that call model APIs:

1. A model ID is hard-coded or configured somewhere, the provider retires it, and nobody
   notices until requests fail.
2. A replacement model "works" on one prompt but changes JSON shape, drops a field or
   refuses a request that used to succeed.

ModelShift makes both visible before deployment: where each model is referenced, what the
provider says about its lifecycle, and what changed in a candidate's outputs.

## What it does

| Capability | Command | Output |
| --- | --- | --- |
| Detect model dependencies | `modelshift scan` | Inventory with file, line, provider, detection method and confidence |
| Check lifecycle status | `modelshift lifecycle check` | Warnings with status, retirement date, replacement, official URL, excerpt, verification timestamp |
| Refresh lifecycle evidence | `modelshift lifecycle refresh` | Updated registry; failed sources keep prior facts and are marked |
| Test a migration | `modelshift test` | Per-case pass/fail, failed validator, failure class, baseline diff |
| Report | `modelshift report` | Self-contained HTML + JSON report |

## Install

Requires Python 3.11 or newer.

```bash
python -m venv .venv
```

Activate the environment in your shell:

```bash
# macOS / Linux
source .venv/bin/activate
```

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

Then install ModelShift and confirm the CLI is available:

```bash
python -m pip install -e .
modelshift --version
modelshift --help
```

For development, install the optional test dependency and run the test suite from the
active virtual environment:

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
```

If `modelshift` is not found, activate the virtual environment; the equivalent module
entry point is `python -m modelshift`. Python versions below 3.11 are not supported.
See [CLI reference](docs/CLI.md) for command options and exit codes.

## Quickstart

```bash
# 1. Find model references (no network, no execution of the target project)
modelshift scan fixtures/sample-project

# 2. Attach lifecycle evidence from the curated registry
modelshift lifecycle check fixtures/sample-project

# 3. Compare a candidate model against saved outputs (fully offline)
modelshift test \
  --suite fixtures/suites/valid-suite.yaml \
  --candidate claude-sonnet-4-20250514 \
  --incumbent claude-2.1 \
  --outputs fixtures/suites/candidate-outputs.json

# 4. Render the combined report for the latest scan and run
modelshift report --out modelshift-report.html
```

If you run the report command again with the same output path, add `--force` to replace
the existing report files.

Step 3 prints `3 failed` for the fixture suite, because the fixture deliberately contains
a dropped required field, a changed baseline sentence and a malformed JSON response.

## Reproducible demo (no API keys)

```bash
python -m scripts.demo
```

The demo runs all four commands in temporary state and artifact directories. It never
overwrites `examples/recorded-run/`; use `--out DIR` and explicit `--force` to write to
a non-empty chosen directory. It produces `scan.json`, `lifecycle.json`, `run.json`,
`report.html`, `report.json` and a `README.md` describing the recorded run. It exits
non-zero if any expected exit code differs. See [docs/DEMO.md](docs/DEMO.md).

## External Demo Application

[demo-app/](demo-app/) is an independent synthetic customer-support application for
demonstrating ModelShift against a separate project. It uses Python, YAML and TOML model
references, including an environment-selected reference that remains unresolved. Its
stubbed components make no provider API calls.

From the repository root:

```bash
modelshift --state-dir .modelshift/demo-app scan ./demo-app
modelshift --state-dir .modelshift/demo-app lifecycle check ./demo-app
modelshift --state-dir .modelshift/demo-app test --suite fixtures/suites/valid-suite.yaml \
  --candidate claude-sonnet-4-20250514 --incumbent claude-2.1 \
  --outputs fixtures/suites/candidate-outputs.json
modelshift --state-dir .modelshift/demo-app report \
  --out examples/recorded-run/demo-report.html \
  --json-out examples/recorded-run/demo-report.json --force
```

The report shows the scan inventory, unresolved dynamic reference, registry-backed
lifecycle alerts with their evidence states, and the existing fixture suite's offline
migration results. The saved candidate outputs are fixtures, not live inference results.
See [demo-app/README.md](demo-app/README.md) for the application layout, tests and details.

## Commands and exit codes

| Exit code | Meaning |
| --- | --- |
| `0` | Success: nothing failed that the active policy treats as critical |
| `1` | Internal error or unhandled failure |
| `2` | Usage, configuration, manifest or registry error |
| `3` | Critical lifecycle finding under `--ci` (retired, or retirement inside the critical window) |
| `4` | Migration regression under `--ci` (failed cases above the configured threshold) |

The full option list for every command is in [docs/CLI.md](docs/CLI.md).

```bash
modelshift scan PATH        [--format table|json] [--json-out FILE] [--include GLOB] [--exclude GLOB]
modelshift lifecycle check PATH [--registry FILE] [--ci] [--format ...] [--json-out FILE]
modelshift lifecycle refresh    [--registry FILE] [--out FILE] [--live] [--timeout S]
modelshift test --suite FILE --candidate ID [--incumbent ID] [--outputs FILE] [--live]
modelshift report           [--run ID] [--scan ID] [--out FILE] [--json-out FILE] [--format html|json|both]
```

Global options: `--config FILE`, `--state-dir DIR`, `--version`.

## What gets scanned

Supported by default: `.py` (AST plus token patterns), `.json`, `.yaml`/`.yml`, `.toml`,
and opted-in example environment files (`.env.example`, `.env.sample`,
`.env.template`). Real `.env` files, private keys, vendored dependencies, virtual
environments and build output are skipped. The scanned project is never imported or
executed.

Detection covers OpenAI, Anthropic and Google Gemini SDK call shapes, model-ID constants,
provider-neutral configuration keys (`model`, `model_name`, `llm_model`, `deployment`,
`engine`) and model-valued environment example keys. Dynamic references (environment
lookups, f-strings, attributes) are reported as **unresolved**, never guessed. The exact
matrix, false-positive policy and confidence rules are in
[docs/SUPPORTED_PATTERNS.md](docs/SUPPORTED_PATTERNS.md).

## Lifecycle evidence

The bundled registry (`src/modelshift/data/registry.json`) is a curated snapshot: one
record per model ID, each with status, known dates, official replacement when stated, an
official source URL, a captured excerpt and a verification timestamp. Unknown dates stay
`null`; an ID with no record is reported as `unknown`, which is **not** treated as active.

`lifecycle refresh` re-reads approved sources from saved snapshots when a registry supplies
them, or from the official
hosts only with `--live`. A failed or unparsable source never deletes facts: affected
records are marked `fetch_failed` with the previous status and verification date intact.
If two approved sources disagree about a model, the record is flagged and the alert says a
review is required. Details: [docs/LIFECYCLE.md](docs/LIFECYCLE.md).

> Re-verify any lifecycle record at its source URL before planning real migration work.
> The shipped registry has no saved source snapshots, so offline `lifecycle refresh` will
> report unavailable source material rather than pretending to refresh. The offline MVP
> does not require refresh; it uses the bundled, evidence-labelled registry.

## Migration testing

A suite manifest declares cases with an input, optional saved baseline, saved candidate
response and deterministic validators (`exact`, `contains`, `regex`, `required_fields`,
`json_valid`, `json_schema`, plus automatic baseline comparison). Invalid manifests fail
with the case ID and field before anything runs.

- Offline mode compares saved candidate responses (`--outputs` or per-case
  `candidate_output`). No provider is called.
- Live mode (`--live`) requires an explicit flag, an API key in the environment, an
  adapter (`openai`, `anthropic`, `gemini`), a request cap and bounded retries; the CLI
  warns that selected inputs will be sent to the provider.
- A case with no saved baseline and no validator is reported **not comparable**, never
  passed.

Schema reference and examples: [docs/MANIFEST.md](docs/MANIFEST.md).

## Reports

`modelshift report` merges the latest scan and the latest run (or explicit `--scan` /
`--run` IDs) from local SQLite state into one self-contained HTML file and a JSON
summary. The HTML has no external assets or scripts, escapes all interpolated values, and
shows the evidence excerpt and source link beside every lifecycle alert, per-case
validator outcomes and a baseline diff. Secrets are redacted before anything is stored or
rendered.

An example recorded run is committed under
[`examples/recorded-run/report.html`](examples/recorded-run/report.html).
Reports use portable repository labels and suite filenames rather than machine-specific
absolute paths. Internal local state retains the original paths where required.

## Configuration

Copy [`modelshift.example.yaml`](modelshift.example.yaml) to `modelshift.yaml` in the
repository you are scanning. Every field is optional; defaults are documented in the
example file. Unknown keys are an error rather than silently ignored.

`--state-dir` (default `.modelshift/`) holds `modelshift.sqlite3` and, after a refresh,
`registry.json` which automatically takes precedence over the bundled registry.

## Privacy and security

- Scanning is static: no import, no execution, no shell call, no network.
- Repository analysis is local. Only `test --live` sends data out, and only the selected
  case inputs.
- API keys are read from `MODELSHIFT_API_KEY` or the provider variable
  (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`/`GOOGLE_API_KEY`). They are
  never logged, stored, or rendered.
- Snippets, outputs, errors and excerpts pass through a redactor for common credential
  shapes before storage or reporting.
- Secret-bearing files are skipped by name and never decoded.

## Limitations

- Detection is bounded by the written pattern matrix. Model IDs built at runtime, read
  from a database, or used in unsupported languages are not found; unresolved references
  are listed separately.
- Lifecycle facts cover only registry entries. `unknown` means "no evidence", not "safe".
- The bundled registry is a curated demonstration snapshot. Re-verify dates at the source.
- A passing suite means the configured checks passed for those cases. It does **not**
  prove behavioural equivalence, latency or cost parity, or production safety.
- Provider-side aliases, sampling and routing can change outputs between runs; exact
  replay is not guaranteed.
- Live adapters implement the documented OpenAI-compatible, Anthropic and Gemini request
  shapes and are covered by mocked-HTTP tests for request building, extraction, retries,
  rate limits and timeouts, but were not run against real accounts in this build. Provider pricing is not modelled, so no cost estimate is emitted.
- Previously verified on Windows with Python 3.12; release-preparation checks also ran on
  macOS with Python 3.15. Linux has not been exercised. The code uses portable
  standard-library/pure-Python dependencies.

## Verification performed

- `python scripts/verify.py` — end-to-end audit of every command, payload and exit code
  (75 checks; two warnings report unverified lifecycle evidence). Run it after
  `pip install -e .`; no dev extras needed.
- `pytest -q` — **156 tests passing**: scanner and fixtures, configuration parsing,
  lifecycle matching and freshness, source refresh including failure and conflict
  handling, manifest validation, every validator, runner classification, reporting and
  redaction, storage, CLI exit codes, plus a performance test.
- Sample fixture scan: 10 files scanned, 2 skipped, 20 findings (13 confirmed, 3 review
  candidates, 4 unresolved), matching `fixtures/sample-project-expected.json`.
- 1,000-file scan: **1.04 s** in the latest verification run on macOS/Python 3.15
  (target: under 15 s).
- End-to-end demo: scan → lifecycle alerts → offline migration suite → HTML/JSON report,
  all offline.

## Project layout

```
src/modelshift/
  cli.py            commands, console output, exit codes
  scanner.py        static Python/config scanning and exclusions
  configfiles.py    JSON / YAML / TOML / env-example parsers
  patterns.py       the supported detection matrix
  lifecycle.py      registry, exact/alias matching, alerts and severity
  sources.py        approved-source refresh, parsing, conflict detection
  manifest.py       suite manifest validation and path resolution
  validators.py     deterministic checks
  compare.py        structural JSON and text diffs
  adapters.py       OpenAI-compatible, Anthropic and Gemini live adapters
  runner.py         offline replay and live execution
  reporting.py      HTML/JSON report builder
  storage.py        SQLite state
  data/             bundled registry and report template
fixtures/           sample project, synthetic registry, migration suites
tests/              156 tests
scripts/            demo and fixture-expectation generator
docs/               TRD, decisions, pattern matrix, manifest, lifecycle, CLI, demo
```

## Documentation

- [Technical requirements (TRD)](docs/TRD.md)
- [Decision log](docs/DECISIONS.md) · [open decisions, now resolved](docs/OPEN_DECISIONS.md)
- [Supported patterns](docs/SUPPORTED_PATTERNS.md)
- [Lifecycle model and evidence](docs/LIFECYCLE.md)
- [Migration manifest](docs/MANIFEST.md)
- [CLI reference](docs/CLI.md)
- [Running on macOS](docs/RUN_ON_MACOS.md)
- [Demo walkthrough](docs/DEMO.md)
- [Project status](docs/PROJECT_STATUS.md) · [PRD audit](docs/PRD_AUDIT.md)
- [Draft PRD v1.0](docs/reference/ModelShift_PRD_v1.0.pdf)

## Authors

Thushar (NNM24CS273) and Bhavish Bekal (NNM24CS063) — college minor project.
