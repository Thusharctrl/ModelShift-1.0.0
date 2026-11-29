# Demo walkthrough

The demo is fully offline: no API keys, no provider calls, no network. It scans the
bundled fixture project, checks the curated lifecycle registry, replays saved candidate
outputs and renders the report.

```bash
python -m scripts.demo
```

## What the script does

| Step | Command | Expected exit |
| --- | --- | --- |
| 1 | `scan fixtures/sample-project --format json --json-out <temporary-output>/scan.json` | 0 |
| 2 | `lifecycle check fixtures/sample-project --format json --json-out <temporary-output>/lifecycle.json` | 0 |
| 3 | `test --suite fixtures/suites/valid-suite.yaml --candidate claude-sonnet-4-20250514 --incumbent claude-2.1 --outputs fixtures/suites/candidate-outputs.json --format json --json-out <temporary-output>/run.json` | 0 |
| 4 | `report --out <temporary-output>/report.html --json-out <temporary-output>/report.json` | 0 |
| 5 | `lifecycle check fixtures/sample-project --ci` | 3 (critical retirement) |
| 6 | `test --suite … --candidate … --outputs … --ci` | 4 (failing cases) |

Steps 5 and 6 prove the CI policy without producing artifacts. State lives in a temporary
directory. By default artifacts are written to a newly created temporary directory;
the committed files under `examples/recorded-run/` are dated reference artifacts and are
never overwritten. Their results may differ from a fresh run with the current registry.
Use `python -m scripts.demo --out DIR --force` only when replacement is intended.
To reproduce the committed fixture run in place, use
`python -m scripts.demo --out examples/recorded-run --force`; generated JSON and reports
record portable repository labels instead of machine-specific absolute paths.

## What to look at

`examples/recorded-run/report.html` — open it in a browser:

- **Summary** — 10 files scanned, 20 detected references, 7 critical and 4 warning alerts.
- **Lifecycle warnings** — seven exact matches to retired records are critical; four
  unknown lifecycle records remain warnings. Two retired records have `unverified`
  source status, so their retained lifecycle facts are visibly uncertain rather than
  treated as freshly verified.
- **Dependency inventory** — each finding with provider, path:line, detection type,
  confidence and review state, including the dynamic references that are marked
  `unresolved` instead of being guessed.
- **Unresolved model references** — `os.getenv(...)`, `CLAUDE_MODEL`, `settings['model']`.
- **Migration test run** — 6 cases: 2 passed, 3 failed, 1 not comparable, with the failing
  validator, failure class and baseline diff for each failure.
- **Limitations** — what a passing run does and does not prove.

`examples/recorded-run/report.json` — the same content machine-readably, suitable for CI
diffing. `scan.json`, `lifecycle.json` and `run.json` are the intermediate payloads.

## Reading the result

- `ticket-001-schema` passes: the saved candidate output is structurally identical to the
  baseline and satisfies the JSON Schema.
- `ticket-003-missing-field` fails with `missing_required_field`: the candidate dropped
  `priority`, which also violates the schema.
- `ticket-004-contains` passes its content checks but fails `baseline_mismatch`: the
  sentence changed from "go to" to "reach".
- `ticket-005-no-baseline` is `not_comparable`: nothing was saved for it, so it is neither
  passed nor failed.
- `ticket-006-malformed-json` fails with `malformed_json`: the response was prose.

## Running the same flow on your own repository

```bash
modelshift scan . --format table
modelshift lifecycle check . --ci        # exit 3 if something is retired
modelshift test --suite path/to/suite.yaml --candidate your-new-model \
  --incumbent your-old-model --outputs path/to/saved-outputs.json
modelshift report --out modelshift-report.html
```

To generate a real baseline set for your own cases, run your incumbent once, save each
response keyed by `case_id` (the `--outputs` format), commit it, and replay it in CI.
