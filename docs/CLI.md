# CLI reference

```
modelshift [--config FILE] [--state-dir DIR] [--version] COMMAND ...
```

Global options must come before the command name.

| Global option | Meaning |
| --- | --- |
| `--config FILE` | Use this configuration file instead of discovering `modelshift.yaml` / `modelshift.yml` / `.modelshift.yaml` in the analysed directory. |
| `--state-dir DIR` | Where local state lives (default `.modelshift`). Holds `modelshift.sqlite3` and, after a refresh, a `registry.json` that takes precedence over the bundled registry. |
| `--version` | Print `ModelShift 1.0.0` and exit 0. |

## `modelshift scan`

Detect model references only. No lifecycle registry is loaded, no network is used, and
the scanned project is never executed.

| Option | Default | Meaning |
| --- | --- | --- |
| `PATH` | `.` | Repository directory to scan. Must be a directory. |
| `--format`, `-f` | `table` | `table` for humans, `json` for machines. Invalid values exit 2. |
| `--json-out FILE` | – | Also write the JSON payload to a file. |
| `--include GLOB` | `*` | Repeatable. When given, replaces the configured include list. |
| `--exclude GLOB` | – | Repeatable. Added to the configured exclude list. |

Exit codes: `0` on success, `2` for usage errors.

## `modelshift lifecycle check`

Scans, then matches every detected model ID against the lifecycle registry.

| Option | Default | Meaning |
| --- | --- | --- |
| `PATH` | `.` | Repository directory to scan and check. |
| `--registry FILE` | configured | Explicit lifecycle registry to use. |
| `--format`, `-f` | `table` | `table` or `json`. |
| `--json-out FILE` | – | Write the scan + alerts JSON payload. |
| `--ci` | off | Enable the CI policy (see below). |
| `--include`, `--exclude` | – | As for `scan`. |

Exit codes: `0` normally, `3` under `--ci` when the policy triggers, `2` for usage
errors.

CI policy (`--ci`), from `lifecycle` and `ci` settings:

- a critical alert exists and `ci.fail_on_critical` is true (critical = `retired`,
  `scheduled_for_retirement` inside `critical_window_days`, or any status listed in
  `lifecycle.critical_statuses`);
- `ci.fail_on_stale` is true and an alert relies on stale evidence;
- `lifecycle.fail_on_unverified` is true and an alert has no verified source or an
  `unknown` status.

## `modelshift lifecycle refresh`

Re-reads lifecycle evidence for the models in the registry.

| Option | Default | Meaning |
| --- | --- | --- |
| `--registry FILE` | configured | Registry to refresh. |
| `--out FILE` | `<state-dir>/registry.json` | Where to write the refreshed registry. |
| `--live` | off | Allow network retrieval from the approved official hosts only. |
| `--timeout S` | `10` | Per-source timeout. |
| `--format`, `-f` | `table` | `table` or `json`. |

Behaviour:

- Each source is read from its `snapshot_path` when present; otherwise `--live` fetches
  its URL. Without either, the source counts as failed.
- A failed source or unparsable document marks its records `fetch_failed`, keeps their
  previous status, dates and excerpt, and records the attempt time.
- A record the refreshed document no longer mentions becomes `unverified` with its facts
  retained.
- Disagreement between approved sources sets a conflict flag shown in the report.
- The refreshed registry is saved, snapshotted in SQLite, and used automatically by later
  commands because `<state-dir>/registry.json` takes precedence over the bundled registry.

Exit codes: `0` even when individual sources fail (the failure is reported), `2` for
usage or registry errors.

## `modelshift test`

| Option | Default | Meaning |
| --- | --- | --- |
| `--suite`, `-s` | required | Suite manifest (`.yaml`, `.yml` or `.json`). |
| `--candidate` | required | Model ID under test, recorded in the report. |
| `--incumbent` | – | Model being migrated away from, recorded in the report. |
| `--outputs FILE` | – | JSON map of `case_id` to saved candidate response for offline replay. |
| `--live` | off | Send the selected inputs to the configured provider. |
| `--adapter` | `openai` | `openai`, `anthropic` or `gemini`. |
| `--base-url URL` | provider default | Override for gateways. |
| `--max-requests N` | `20` | Hard cap; remaining cases are recorded as `request_cap_reached`. |
| `--timeout S` | `30` | Per-request timeout. |
| `--max-retries N` | `2` | Bounded retries for timeouts and 408/425/429/5xx. |
| `--ci` | off | Exit 4 when failing cases exceed `ci.max_failed_cases`. |
| `--format`, `-f` | `table` | `table` or `json`. |
| `--json-out FILE` | – | Write the run JSON payload. |

Offline precedence for a case's candidate output: the manifest's `candidate_output`, then
the `--outputs` file, then nothing (case becomes `not_comparable`).

Live mode requires a key in `MODELSHIFT_API_KEY` or the provider-specific variable. Without
one the command exits 2 before sending anything. A warning naming the adapter, candidate
and number of case inputs is printed to stderr first.

Exit codes: `0` normally, `4` under `--ci` when `failed + errors > ci.max_failed_cases`,
`2` for usage, manifest or credential errors.

## `modelshift report`

| Option | Default | Meaning |
| --- | --- | --- |
| `--run ID` | latest run | Stored run to include. |
| `--scan ID` | latest scan | Stored scan (or lifecycle check) to include. |
| `--out FILE` | `modelshift-report.html` | HTML path (or the JSON path with `--format json`). |
| `--json-out FILE` | alongside the HTML | JSON path. |
| `--format`, `-f` | `both` | `html`, `json` or `both`. |
| `--force` | off | Allow overwriting existing report artifacts. |

Report JSON uses a portable repository label and suite filename in place of
machine-specific absolute paths. The local state store retains its original paths.

Exit codes: `0` on success, `2` when there is nothing stored yet or an ID is unknown.

## Exit-code contract

| Code | Meaning | Raised by |
| --- | --- | --- |
| 0 | Success, no policy-critical finding | all commands |
| 1 | Internal error | unexpected exception |
| 2 | Usage/configuration/manifest/registry error | argument parsing, validation, missing keys |
| 3 | Critical lifecycle finding | `lifecycle check --ci` |
| 4 | Migration regression | `test --ci` |

## CI examples

```bash
# Fail the pipeline on a retired model or an imminent retirement
modelshift lifecycle check . --ci

# Fail the pipeline on any failing migration case
modelshift test --suite tests/modelshift-suite.yaml \
  --candidate claude-sonnet-4-20250514 \
  --outputs tests/recorded/candidate-outputs.json --ci

# Publish the HTML report as a build artifact
modelshift report --out artifacts/modelshift-report.html
```

Without `--ci`, findings are still printed and stored but the exit code stays 0, so
adoption does not break existing pipelines.
