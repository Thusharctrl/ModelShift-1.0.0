"""Offline end-to-end ModelShift demo: scan -> lifecycle -> test -> report.

No API key, no provider call, no network access. Artifacts are written to
``examples/recorded-run/`` so the recorded run can be inspected and committed.

Run with: python -m scripts.demo [--out DIR] [--force]
"""

from __future__ import annotations

import json
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from modelshift.reporting import portable_report_payload, render_json

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "fixtures" / "sample-project"
SUITE = ROOT / "fixtures" / "suites" / "valid-suite.yaml"
OUTPUTS = ROOT / "fixtures" / "suites" / "candidate-outputs.json"

CANDIDATE = "claude-sonnet-4-20250514"
INCUMBENT = "claude-2.1"


def _run(args: list[str], *, expect: int = 0) -> None:
    print("$ modelshift " + " ".join(args))
    completed = subprocess.run(
        [sys.executable, "-m", "modelshift", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != expect:
        sys.stderr.write(completed.stdout or "")
        sys.stderr.write(completed.stderr or "")
        raise SystemExit(
            f"'modelshift {' '.join(args)}' exited {completed.returncode}, expected {expect}"
        )


def _readme(report: dict) -> str:
    summary = report.get("scan_summary") or {}
    alerts = summary.get("alerts") or {}
    cases = report.get("cases_summary") or {}
    lines = [
        "# Recorded example run",
        "",
        f"Generated on {report.get('generated_at')} with ModelShift {report.get('tool_version')}",
        "by `python -m scripts.demo`.",
        "",
        "Fully offline: no provider calls and no network access. The scan target is",
        "`fixtures/sample-project`; candidate outputs are the saved responses in",
        "`fixtures/suites/candidate-outputs.json`, so nothing here is a live model result.",
        "",
        "| Artifact | Produced by |",
        "| --- | --- |",
        "| `scan.json` | `modelshift scan fixtures/sample-project --format json` |",
        "| `lifecycle.json` | `modelshift lifecycle check fixtures/sample-project --format json` |",
        "| `run.json` | `modelshift test --suite fixtures/suites/valid-suite.yaml --outputs …` |",
        "| `report.html` / `report.json` | `modelshift report` |",
        "",
        "## Results",
        "",
        f"- **Scan**: {summary.get('files_scanned')} files scanned, "
        f"{summary.get('files_skipped')} skipped, {summary.get('findings')} model references "
        f"({summary.get('confirmed')} confirmed, {summary.get('review_candidates')} review "
        f"candidates, {summary.get('unresolved')} unresolved).",
        f"- **Lifecycle**: {alerts.get('critical', 0)} critical, "
        f"{alerts.get('warning', 0)} warning and {alerts.get('info', 0)} informational alerts.",
        f"- **Migration**: {cases.get('total')} cases -> {cases.get('passed')} passed, "
        f"{cases.get('failed')} failed, {cases.get('not_comparable')} not comparable.",
        "",
        "The failures are deliberate: a dropped required field, a changed baseline sentence",
        "and a prose response where JSON was required.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "python -m scripts.demo",
        "```",
        "",
        "`report.html` is self-contained; open it directly in a browser.",
        "",
    ]
    return "\n".join(lines)


def _portable_artifact(path: Path) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(
        render_json(portable_report_payload(payload)),
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the offline ModelShift demonstration safely.")
    parser.add_argument("--out", type=Path, help="artifact directory (defaults to a new temporary directory)")
    parser.add_argument("--force", action="store_true", help="allow writing into a non-empty --out directory")
    args = parser.parse_args()
    out = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix="modelshift-demo-artifacts-"))
    if out.exists() and any(out.iterdir()) and not args.force:
        raise SystemExit(f"refusing to overwrite non-empty output directory: {out} (use --force)")
    out.mkdir(parents=True, exist_ok=True)
    state = Path(tempfile.mkdtemp(prefix="modelshift-demo-"))
    common = ["--state-dir", str(state)]
    try:
        _run(
            [
                *common,
                "scan",
                str(SAMPLE),
                "--format",
                "json",
                "--json-out",
                str(out / "scan.json"),
            ]
        )
        _run(
            [
                *common,
                "lifecycle",
                "check",
                str(SAMPLE),
                "--format",
                "json",
                "--json-out",
                str(out / "lifecycle.json"),
            ]
        )
        _run(
            [
                *common,
                "test",
                "--suite",
                str(SUITE),
                "--candidate",
                CANDIDATE,
                "--incumbent",
                INCUMBENT,
                "--outputs",
                str(OUTPUTS),
                "--format",
                "json",
                "--json-out",
                str(out / "run.json"),
            ]
        )
        _run(
            [
                *common,
                "report",
                "--out",
                str(out / "report.html"),
                "--json-out",
                str(out / "report.json"),
                "--force",
            ]
        )
        # CI policy behaviour, without writing more artifacts.
        _run([*common, "lifecycle", "check", str(SAMPLE), "--ci"], expect=3)
        _run(
            [
                *common,
                "test",
                "--suite",
                str(SUITE),
                "--candidate",
                CANDIDATE,
                "--outputs",
                str(OUTPUTS),
                "--ci",
            ],
            expect=4,
        )
    finally:
        shutil.rmtree(state, ignore_errors=True)

    for name in ("scan.json", "lifecycle.json", "run.json"):
        _portable_artifact(out / name)

    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    (out / "README.md").write_text(_readme(report), encoding="utf-8")

    summary = report.get("scan_summary") or {}
    alerts = summary.get("alerts") or {}
    cases = report.get("cases_summary") or {}
    print()
    print("Demo complete (offline, no provider calls):")
    print(f"  findings  : {summary.get('findings')} across {summary.get('files_scanned')} files")
    print(
        f"  alerts    : {alerts.get('critical', 0)} critical, "
        f"{alerts.get('warning', 0)} warning, {alerts.get('info', 0)} info"
    )
    print(
        f"  cases     : {cases.get('passed')} passed, {cases.get('failed')} failed, "
        f"{cases.get('not_comparable')} not comparable"
    )
    print(f"  report    : {out / 'report.html'}")
    print(f"  payload   : {out / 'report.json'}")


if __name__ == "__main__":
    main()
