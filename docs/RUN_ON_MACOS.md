# Running ModelShift on macOS

Complete, copy-paste steps. Everything here is offline except `pip install` and the
optional `--live` provider run.

> The offline CLI and test suite were exercised on macOS/Python 3.15 during release
> preparation. Python 3.11 is the minimum supported version; Linux remains untested.

## 0. What you need

- macOS 12 or newer, Apple Silicon or Intel.
- Terminal (Terminal.app or iTerm).
- Python 3.11 or newer.
- About 150 MB of disk for the virtual environment.

## 1. Unzip the project

```bash
cd ~/Downloads
unzip ModelShift-1.0.0-macos.zip
cd ModelShift-1.0.0
```

If you downloaded the zip through a browser and macOS complains about the archive, use
Finder's "Open" once, or clear the quarantine attribute:

```bash
xattr -dr com.apple.quarantine ~/Downloads/ModelShift-1.0.0-macos.zip
```

## 2. Check Python

```bash
python3 --version
```

`3.11.x`, `3.12.x` or `3.13.x` is fine. If this prints 3.9 (the version bundled with older
macOS), install a newer Python:

```bash
# Homebrew (recommended if you already use it)
brew install python@3.12

# or download the official installer from python.org
```

Then use `python3.12` in every command below instead of `python3`.

## 3. Create the virtual environment and install

```bash
cd ~/Downloads/ModelShift-1.0.0
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .
```

Your prompt should now start with `(.venv)`. Always run the next commands in a shell where
the environment is active; if you open a new terminal, run
`source .venv/bin/activate` again.

Why the virtual environment: recent Homebrew Pythons refuse global installs
(`externally-managed-environment`). A venv avoids that and keeps the project isolated.

## 4. Verify the install

```bash
modelshift --version          # -> ModelShift 1.0.0
modelshift --help             # commands and exit codes
```

If `modelshift: command not found`, the venv is not active. Either activate it or call the
script directly: `.venv/bin/modelshift --version`.

## 5. Run the offline demo (no API keys, no network)

```bash
python -m scripts.demo --out .modelshift-demo
open .modelshift-demo/report.html
```

The demo writes its artifacts to `.modelshift-demo` in this walkthrough. To rerun it in
that non-empty directory, add `--force`; the demo's temporary state directory is removed
when it finishes.

Expected end of output:

```
Demo complete (offline, no provider calls):
  findings  : 20 across 10 files
  alerts    : 7 critical, 4 warning, 0 info
  cases     : 2 passed, 3 failed, 1 not comparable
```

The demo also proves the CI exit codes: `lifecycle check --ci` exits 3 and `test --ci`
exits 4. Those are expected, not failures of the demo.

## 6. Run each command yourself

```bash
# Detect model references
modelshift scan fixtures/sample-project

# Add lifecycle evidence and warnings
modelshift lifecycle check fixtures/sample-project

# Compare saved candidate outputs with the baselines (offline)
modelshift test \
  --suite fixtures/suites/valid-suite.yaml \
  --candidate claude-sonnet-4-20250514 \
  --incumbent claude-2.1 \
  --outputs fixtures/suites/candidate-outputs.json

# Build the combined report from the latest scan and run
modelshift report --out modelshift-report.html
open modelshift-report.html
```

Use it on your own repository:

```bash
modelshift scan ~/code/my-project
modelshift lifecycle check ~/code/my-project --ci
```

## 7. Run the test suite (optional)

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
```

Expected: `156 passed`. One test generates 1,000 files and asserts the scan finishes in
under 15 seconds; on Apple Silicon it typically runs in about a second.

Then run the end-to-end audit (works with just `pip install -e .`):

```bash
python scripts/verify.py
```

Expected: `AUDIT RESULT: 75/75 checks passed`, with warnings for unverified lifecycle
evidence that is intentionally not counted as verified.

## 8. Optional: a live provider run

Live mode sends the selected case inputs to the provider. It is never implicit.

```bash
export OPENAI_API_KEY="..."          # or MODELSHIFT_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY

modelshift test \
  --suite fixtures/suites/clean-suite.yaml \
  --candidate gpt-4o-mini \
  --live --adapter openai --max-requests 2
```

- The key is read from the environment and never printed or stored.
- `--max-requests` is a hard cap; `--max-retries` bounds 429/5xx retries.
- `--base-url` points at a gateway if you use one.
- Live adapters are covered by mocked-HTTP tests only; this is the first real call.

To avoid exporting keys permanently, put the export in a local file you do not commit and
`source` it, or use a tool like `direnv`.

## 9. Use it in CI

```bash
modelshift lifecycle check . --ci         # exit 3 on a retired / imminent model
modelshift test --suite suite.yaml --candidate new-model \
  --outputs recorded-outputs.json --ci    # exit 4 on regressions
modelshift report --out artifacts/modelshift-report.html
```

## 10. Where things are written

| Path | Contents |
| --- | --- |
| `.modelshift/modelshift.sqlite3` | stored scans, runs, artifacts, registry snapshots |
| `.modelshift/registry.json` | refreshed registry (created by `lifecycle refresh`) |
| `modelshift-report.html` / `.json` | report output you asked for |

With the explicit demo output path in step 5, generated demo artifacts are in
`.modelshift-demo`. Without `--out`, the demo writes artifacts to a new temporary directory
and prints its path; its temporary state directory is removed when it finishes. Pip may
also use its normal cache outside the project. There is no telemetry.

Reset everything:

```bash
rm -rf .modelshift .venv modelshift-report.html modelshift-report.json
```

## 11. Troubleshooting

| Symptom | Fix |
| --- | --- |
| `python3: command not found` | Install Xcode Command Line Tools: `xcode-select --install`, or install Python from python.org. |
| `No module named venv` | The Python build lacks venv support; use Homebrew `python@3.12` or python.org. |
| `error: externally-managed-environment` | You are installing outside a venv. Run `python3 -m venv .venv && source .venv/bin/activate`. |
| `modelshift: command not found` | Activate the venv (`source .venv/bin/activate`) or use `.venv/bin/modelshift`. |
| `ERROR: Package 'modelshift' requires a different Python` | You are on 3.10 or older. Use `python3.12 -m venv .venv`. |
| `ssl.SSLCertVerificationError` during pip | Update pip (`python -m pip install -U pip`); on managed Macs, set your corporate certificate bundle instead of disabling TLS. |
| `zsh: no matches found: .[dev]` | Quote the extra: `pip install -e ".[dev]"`. |
| Report opens but links look plain | Evidence URLs are external official pages; the report itself has no external assets. |
| `lifecycle check --ci` exits 3 | Working as intended: the fixture contains retired models. Drop `--ci` for a non-breaking run. |
| `test --ci` exits 4 | Working as intended: the fixture suite has deliberate regressions. |
| Live run exits 2 mentioning an API key | No key in the environment for that adapter; see step 8. |

## 12. Uninstall

```bash
deactivate
cd ..
rm -rf ModelShift-1.0.0
```

Nothing was installed system-wide.
