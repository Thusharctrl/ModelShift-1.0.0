# Recorded example run

Generated on 2026-11-29T09:23:38.611206Z with ModelShift 1.0.0
by `python -m scripts.demo`.

Fully offline: no provider calls and no network access. The scan target is
`fixtures/sample-project`; candidate outputs are the saved responses in
`fixtures/suites/candidate-outputs.json`, so nothing here is a live model result.

| Artifact | Produced by |
| --- | --- |
| `scan.json` | `modelshift scan fixtures/sample-project --format json` |
| `lifecycle.json` | `modelshift lifecycle check fixtures/sample-project --format json` |
| `run.json` | `modelshift test --suite fixtures/suites/valid-suite.yaml --outputs …` |
| `report.html` / `report.json` | `modelshift report` |

## Results

- **Scan**: 10 files scanned, 2 skipped, 20 model references (13 confirmed, 3 review candidates, 4 unresolved).
- **Lifecycle**: 7 critical, 4 warning and 0 informational alerts.
- **Migration**: 6 cases -> 2 passed, 3 failed, 1 not comparable.

The failures are deliberate: a dropped required field, a changed baseline sentence
and a prose response where JSON was required.

## Reproduce

```bash
python -m scripts.demo
```

`report.html` is self-contained; open it directly in a browser.
