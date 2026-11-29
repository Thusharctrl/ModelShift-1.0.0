"""End-to-end audit of a ModelShift checkout, driving only the installed CLI.

Usage:
    python scripts/verify.py [project-root]

Runs every command (scan, lifecycle check/refresh, test, report), inspects the JSON and
HTML payloads, exercises the exit-code contract, checks the bundled registry and measures
scan performance. Prints PASS/FAIL per check and exits non-zero if anything fails.

This script only needs the package itself (`pip install -e .`), not the dev extras.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_ROOT
PY = sys.executable
CHECKS: list[tuple[bool, str, str]] = []
WARNINGS: list[tuple[str, str]] = []
SECRET_ENV = (
    "MODELSHIFT_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)


def check(ok: bool, label: str, detail: str = "") -> None:
    CHECKS.append((bool(ok), label, detail))


def warn(label: str, detail: str = "") -> None:
    WARNINGS.append((label, detail))


def _valid_https_url(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
        _ = parsed.port
        return (
            parsed.scheme == "https"
            and parsed.hostname is not None
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def _valid_verification_timestamp(value) -> bool:
    if not isinstance(value, str) or "T" not in value:
        return False
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _has_verified_evidence(record) -> bool:
    return (
        record.get("source_status", "ok") == "ok"
        and _valid_https_url(record.get("source_url"))
        and _valid_verification_timestamp(record.get("verified_at"))
    )


def run(args, expect=0, state=None, timeout=240):
    """Run `python -m modelshift <args>` with provider keys removed from the environment."""
    env = dict(os.environ)
    for name in SECRET_ENV:
        env.pop(name, None)
    command = [PY, "-m", "modelshift"]
    if state is not None:
        command += ["--state-dir", str(state)]
    command += [str(item) for item in args]
    proc = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )
    check(
        proc.returncode == expect,
        f"exit {proc.returncode} == {expect}",
        " ".join(str(item) for item in args),
    )
    return proc


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="ms-audit-"))
    state = work / "state"
    sample = ROOT / "fixtures" / "sample-project"
    suites = ROOT / "fixtures" / "suites"
    test_registry = ROOT / "fixtures" / "registries" / "test-registry.json"
    scan_json = work / "scan.json"
    report_html = work / "report.html"
    report_json = work / "report.json"

    # ---- CLI surface -------------------------------------------------------
    version = run(["--version"])
    check("ModelShift 1.0.0" in version.stdout, "version string")

    help_text = run(["--help"]).stdout
    check(
        all(token in help_text for token in ("scan", "lifecycle", "test", "report")),
        "help lists all commands",
    )
    check(
        "Exit codes" in help_text and "3" in help_text and "4" in help_text,
        "help documents exit codes",
    )

    scan_table = run(["scan", sample], state=state).stdout
    check("Findings   : 20 total" in scan_table, "scan table shows 20 findings")
    check("13 confirmed" in scan_table, "scan table shows 13 confirmed")

    run(["scan", sample, "--format", "json", "--json-out", scan_json], state=state)
    scan_payload = json.loads(scan_json.read_text(encoding="utf-8"))
    stats = scan_payload["scan"]["stats"]
    check(stats["findings"] == 20, "scan JSON findings == 20", str(stats["findings"]))
    check(stats["confirmed"] == 13, "confirmed == 13", str(stats["confirmed"]))
    check(stats["review_candidates"] == 3, "review candidates == 3")
    check(stats["unresolved"] == 4, "unresolved == 4")
    check(stats["files_scanned"] == 10, "files scanned == 10")
    check(stats["files_skipped"] == 2, "files skipped == 2")
    check(
        scan_payload["scan"]["skipped_reasons"].get("secret-bearing file") == 1,
        ".env skipped as secret-bearing",
    )

    included = run(
        ["scan", sample, "--include", "app/*", "--format", "json"], state=state
    ).stdout
    included_payload = json.loads(included)
    check(
        all(f["path"].startswith("app/") for f in included_payload["scan"]["findings"]),
        "--include filters paths",
    )

    run(["scan", work / "does-not-exist"], expect=2, state=state)
    run(["scan", sample, "--format", "yaml"], expect=2, state=state)

    # ---- lifecycle ---------------------------------------------------------
    lifecycle_table = run(["lifecycle", "check", sample], state=state).stdout
    check("Lifecycle warnings" in lifecycle_table, "lifecycle check produced alerts")

    run(["lifecycle", "check", sample, "--ci"], expect=3, state=state)
    run(
        ["lifecycle", "check", sample, "--ci", "--registry", test_registry],
        expect=0,
        state=state,
    )

    alert_json = work / "lifecycle.json"
    run(
        ["lifecycle", "check", sample, "--format", "json", "--json-out", alert_json],
        state=state,
    )
    alerts = json.loads(alert_json.read_text(encoding="utf-8"))["scan"]["alerts"]
    check(bool(alerts), "lifecycle alerts in payload", str(len(alerts)))
    check(
        all(
            not alert.get("source_url") or _valid_https_url(alert.get("source_url"))
            for alert in alerts
        ),
        "alerts with a source URL use HTTPS",
    )
    verified_alerts = [a for a in alerts if a.get("source_status") == "ok"]
    check(
        all(
            _has_verified_evidence(alert)
            and alert.get("excerpt")
            for alert in verified_alerts
        ),
        "verified alerts carry valid URLs, timestamps and excerpts",
        ", ".join(
            alert.get("model_id", "<unknown>")
            for alert in verified_alerts
            if not (
                _has_verified_evidence(alert) and alert.get("excerpt")
            )
        ),
    )
    unverified_alerts = [
        alert for alert in alerts if alert.get("source_status") == "unverified"
    ]
    warn(
        "unverified lifecycle alerts are excluded from verified evidence",
        f"{len(unverified_alerts)} unverified alert(s): "
        + ", ".join(alert.get("model_id", "<unknown>") for alert in unverified_alerts),
    )
    critical = sorted(a["model_id"] for a in alerts if a["severity"] == "critical")
    check("gpt-4" in critical and "gpt-3.5-turbo" in critical, "retired OpenAI models are critical")
    monthly = next(a for a in alerts if a["model_id"] == "gpt-4")
    check(
        monthly["status"] == "retired" and monthly["replacement_id"] == "gpt-5.6-sol",
        "gpt-4 retired with current listed replacement",
    )

    refreshed = work / "registry.json"
    refresh_out = run(
        [
            "lifecycle",
            "refresh",
            "--registry",
            test_registry,
            "--out",
            refreshed,
            "--format",
            "json",
        ],
        state=state,
    ).stdout
    refresh_payload = json.loads(refresh_out[refresh_out.index("{") :])
    check(
        {"acme-missing", "acme-json"} <= set(refresh_payload["failed_sources"]),
        "refresh reports failed sources",
    )
    saved_registry = json.loads(refreshed.read_text(encoding="utf-8"))
    failed_records = [
        record
        for record in saved_registry["records"]
        if record.get("source_status") == "fetch_failed"
    ]
    check(len(failed_records) >= 2, "failed refresh marks records, keeps them")
    check(
        any(record.get("excerpt") for record in failed_records),
        "failed refresh preserves the prior excerpt",
    )

    # ---- migration tests ---------------------------------------------------
    run_id_json = work / "run.json"
    run(
        [
            "test",
            "--suite",
            suites / "valid-suite.yaml",
            "--candidate",
            "claude-sonnet-4-20250514",
            "--incumbent",
            "claude-2.1",
            "--outputs",
            suites / "candidate-outputs.json",
            "--format",
            "json",
            "--json-out",
            run_id_json,
        ],
        state=state,
    )
    run_payload = json.loads(run_id_json.read_text(encoding="utf-8"))["run"]
    summary = run_payload["summary"]
    check(
        summary
        == {
            "total": 6,
            "passed": 2,
            "failed": 3,
            "errors": 0,
            "not_comparable": 1,
            "regression_rate": 0.5,
        },
        "run summary matches fixture",
        json.dumps(summary),
    )
    classes = {
        case["case_id"]: case.get("failure_class") for case in run_payload["cases"]
    }
    check(
        classes["ticket-003-missing-field"] == "missing_required_field",
        "missing field class",
    )
    check(
        classes["ticket-004-contains"] == "baseline_mismatch",
        "baseline mismatch class",
    )
    check(classes["ticket-006-malformed-json"] == "malformed_json", "malformed JSON class")
    check(classes["ticket-005-no-baseline"] == "not_comparable", "not comparable class")
    check(
        len([case for case in run_payload["cases"] if case.get("diff")]) >= 3,
        "baseline diffs recorded",
    )

    run(
        [
            "test",
            "--suite",
            suites / "valid-suite.yaml",
            "--candidate",
            "claude-sonnet-4-20250514",
            "--outputs",
            suites / "candidate-outputs.json",
            "--ci",
        ],
        expect=4,
        state=state,
    )
    run(
        [
            "test",
            "--suite",
            suites / "clean-suite.yaml",
            "--candidate",
            "candidate-model",
            "--ci",
        ],
        expect=0,
        state=state,
    )
    no_outputs = run(
        [
            "test",
            "--suite",
            suites / "valid-suite.yaml",
            "--candidate",
            "candidate-model",
            "--format",
            "json",
        ],
        state=state,
    ).stdout
    check(
        json.loads(no_outputs)["run"]["summary"]["not_comparable"] == 5,
        "missing outputs -> 5 not comparable",
    )
    invalid = run(
        [
            "test",
            "--suite",
            suites / "invalid-suite.yaml",
            "--candidate",
            "candidate-model",
        ],
        expect=2,
        state=state,
    )
    check("case_id" in (invalid.stdout + invalid.stderr), "invalid manifest names the field")
    live = run(
        [
            "test",
            "--suite",
            suites / "clean-suite.yaml",
            "--candidate",
            "candidate-model",
            "--live",
        ],
        expect=2,
        state=state,
    )
    check("API key" in (live.stdout + live.stderr), "live run refuses without a key")

    # ---- report ------------------------------------------------------------
    run(["report", "--out", report_html, "--json-out", report_json], state=state)
    check(report_html.is_file(), "HTML report written")
    check(report_json.is_file(), "JSON report written")
    html = report_html.read_text(encoding="utf-8")
    report_payload = json.loads(report_json.read_text(encoding="utf-8"))
    check(report_payload["scan"]["stats"]["findings"] == 20, "report includes scan")
    check(
        report_payload["migration"]["run"]["summary"]["total"] == 6,
        "report includes run",
    )
    check(
        "https://developers.openai.com/api/docs/deprecations" in html,
        "report links official evidence",
    )
    check("text-davinci-003" in html, "report names the retired fixture model")
    check("ticket-003-missing-field" in html, "report names failing case")
    check("Limitations" in html and "does not prove" in html, "report carries limitations")
    check("<script" not in html.lower(), "no scripts in report")
    check("{{" not in html and "{%" not in html, "no unrendered template markers")
    check('src="http' not in html.lower(), "no external assets in report")
    check(report_payload["tool_version"] == "1.0.0", "report records tool version")
    check(bool(report_payload["config_hash"]), "report records config hash")

    combined = json.dumps(report_payload) + html
    check(
        "should-never-be-scanned" not in combined,
        "real .env secret never reaches the report",
    )
    check("sk-fixture-live" not in combined, "no fixture credential in the report")

    run(["report", "--run", "missing-run"], expect=2, state=state)
    run(["report"], expect=2, state=work / "empty-state")

    # ---- registry integrity -------------------------------------------------
    registry = json.loads(
        (ROOT / "src" / "modelshift" / "data" / "registry.json").read_text(
            encoding="utf-8"
        )
    )
    check(len(registry["records"]) == 14, "bundled registry has 14 records")
    check(len(registry["sources"]) == 3, "bundled registry has 3 official sources")
    check(len(registry["aliases"]) == 4, "bundled registry has 4 curated aliases")
    verified_records = [
        record
        for record in registry["records"]
        if record.get("source_status", "ok") == "ok"
    ]
    check(
        all(_has_verified_evidence(record) for record in verified_records),
        "verified records have valid HTTPS sources and timestamps",
        ", ".join(
            record.get("model_id", "<unknown>")
            for record in verified_records
            if not _has_verified_evidence(record)
        ),
    )
    verified_record_count = sum(
        _has_verified_evidence(record) for record in registry["records"]
    )
    unverified_records = [
        record
        for record in registry["records"]
        if record.get("source_status") == "unverified"
    ]
    warn(
        "unverified registry records are not counted as verified",
        f"{len(unverified_records)} unverified record(s): "
        + ", ".join(
            record.get("model_id", "<unknown>") for record in unverified_records
        )
        + f"; {verified_record_count} verified record(s)",
    )
    unknown_records = [
        record
        for record in registry["records"]
        if record.get("status") == "unknown"
    ]
    check(
        bool(unknown_records)
        and all(
            record.get("shutdown_at") is None
            and record.get("source_status") == "unverified"
            and not record.get("verified_at")
            for record in unknown_records
        ),
        "unknown lifecycle records remain unverified without inferred dates",
        ", ".join(
            record.get("model_id", "<unknown>")
            for record in unknown_records
            if not (
                record.get("shutdown_at") is None
                and record.get("source_status") == "unverified"
                and not record.get("verified_at")
            )
        ),
    )

    # ---- performance -------------------------------------------------------
    perf = work / "perf"
    perf.mkdir()
    body = 'from openai import OpenAI\nclient = OpenAI()\nMODEL = "gpt-4o-mini"\n'
    for index in range(1000):
        (perf / f"module_{index:04d}.py").write_text(body, encoding="utf-8")
    started = time.perf_counter()
    run(["scan", perf, "--format", "json", "--json-out", work / "perf.json"], state=state)
    elapsed = time.perf_counter() - started
    check(elapsed < 15.0, f"1000-file scan {elapsed:.2f}s < 15s")
    perf_payload = json.loads((work / "perf.json").read_text(encoding="utf-8"))
    check(perf_payload["scan"]["stats"]["files_scanned"] == 1000, "1000 files scanned")

    # ---- summary -----------------------------------------------------------
    failures = [item for item in CHECKS if not item[0]]
    for ok, label, detail in CHECKS:
        status = "PASS" if ok else "FAIL"
        print(f"{status}  {label}" + (f"  [{detail}]" if detail and not ok else ""))
    for label, detail in WARNINGS:
        print(f"WARN  {label}" + (f"  [{detail}]" if detail else ""))
    print()
    print(f"AUDIT RESULT: {len(CHECKS) - len(failures)}/{len(CHECKS)} checks passed")
    print(f"AUDIT WARNINGS: {len(WARNINGS)}")
    if failures:
        print("FAILED CHECKS:")
        for _, label, detail in failures:
            print(f"  - {label} ({detail})")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
