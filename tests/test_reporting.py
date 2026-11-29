"""HTML/JSON report generation, redaction and self-containment."""

from __future__ import annotations

import json

import pytest

from modelshift import DISCLAIMER
from modelshift.lifecycle import Registry, evaluate_findings
from modelshift.reporting import (
    build_report_payload,
    portable_report_payload,
    render_html,
    render_json,
    run_payload,
    scan_payload,
    write_report,
)
from modelshift.runner import RecordedOutputs, run_suite
from modelshift.scanner import finalize_stats, scan_repository
from modelshift.settings import Settings


def _scan_body(sample_project, settings):
    scan = scan_repository(sample_project, settings)
    registry = Registry.load()
    alerts = evaluate_findings(scan.findings, registry, settings.lifecycle)
    finalize_stats(scan, alerts)
    return scan_payload(scan, settings, registry_id=registry.registry_id)


def _run_body(valid_suite, suites_dir, settings):
    recorded = RecordedOutputs.from_file(suites_dir / "candidate-outputs.json")
    run = run_suite(
        valid_suite,
        candidate="claude-sonnet-4-20250514",
        incumbent="claude-2.1",
        recorded=recorded,
    )
    return run_payload(run, valid_suite, settings)


def _payload(sample_project, valid_suite, suites_dir):
    settings = Settings()
    return build_report_payload(
        scan_body=_scan_body(sample_project, settings),
        run_body=_run_body(valid_suite, suites_dir, settings),
        settings=settings,
    )


def test_report_contains_evidence_inventory_and_cases(
    sample_project, valid_suite, suites_dir
):
    payload = _payload(sample_project, valid_suite, suites_dir)
    html = render_html(payload)

    assert "AI model dependency" in html
    assert DISCLAIMER.split(".")[0] in html
    assert "text-davinci-003" in html
    assert "https://developers.openai.com/api/docs/deprecations" in html
    assert "ticket-003-missing-field" in html
    assert "baseline_mismatch" in html
    assert "Unresolved model references" in html
    assert "Limitations" in html
    assert payload["scan_summary"]["findings"] == 20
    critical_alerts = {
        alert["model_id"]
        for alert in payload["scan"]["alerts"]
        if alert["severity"] == "critical"
    }
    assert critical_alerts == {
        "claude-2.1",
        "claude-3-5-sonnet-20241022",
        "claude-3-sonnet-20240229",
        "claude-sonnet-4-20250514",
        "gpt-3.5-turbo",
        "gpt-4",
        "text-davinci-003",
    }
    assert payload["scan_summary"]["alerts"]["critical"] == len(critical_alerts)
    assert payload["cases_summary"]["failed"] == 3
    assert payload["cases_summary"]["not_comparable"] == 1


def test_html_is_self_contained(sample_project, valid_suite, suites_dir):
    html = render_html(_payload(sample_project, valid_suite, suites_dir)).lower()
    assert "<script" not in html
    assert "<link" not in html
    assert 'src="http' not in html
    assert "stylesheet" not in html


def test_json_report_is_parseable(sample_project, valid_suite, suites_dir):
    data = json.loads(render_json(_payload(sample_project, valid_suite, suites_dir)))
    assert data["schema_version"] == 1
    assert data["migration"]["run"]["summary"]["total"] == 6
    registry = Registry.load()
    assert data["registry_id"] == registry.registry_id
    assert registry.registry_id == f"modelshift-curated-{registry.updated_at[:10]}"
    assert len(data["scan"]["findings"]) == 20
    assert data["migration"]["suite"]["suite_hash"]


def test_report_paths_are_portable_in_html_and_json(
    sample_project, valid_suite, suites_dir
):
    settings = Settings()
    scan_body = _scan_body(sample_project, settings)
    run_body = _run_body(valid_suite, suites_dir, settings)
    scan_path = "/Users/example/project/demo-app"
    suite_path = "/Users/example/project/suites/support-suite.yaml"
    scan_body["repository"]["path"] = scan_path
    scan_body["repository"]["label"] = "demo-app"
    scan_body["scan"]["repo_path"] = scan_path
    scan_body["scan"]["findings"][0]["path"] = "app/chatbot.py"
    run_body["repository"]["path"] = "/Users/example/project/suites"
    run_body["suite"]["path"] = suite_path

    payload = build_report_payload(
        scan_body=scan_body, run_body=run_body, settings=settings
    )
    serialized = render_json(payload)
    html = render_html(payload)

    assert payload["repository"]["path"] == "demo-app"
    assert payload["scan"]["repo_path"] == "demo-app"
    assert payload["scan"]["findings"][0]["path"] == "app/chatbot.py"
    assert payload["migration"]["suite"]["path"] == "support-suite.yaml"
    assert scan_path not in serialized + html
    assert "/Users/example/project/suites" not in serialized + html
    assert "demo-app" in html
    assert scan_body["scan"]["repo_path"] == scan_path
    assert run_body["suite"]["path"] == suite_path

    portable_run = portable_report_payload(run_body)
    assert portable_run["suite"]["path"] == "support-suite.yaml"
    assert run_body["suite"]["path"] == suite_path

    run_only = build_report_payload(
        scan_body=None, run_body=run_body, settings=settings
    )
    assert run_only["repository"]["path"] == "suites"
    assert run_only["migration"]["suite"]["path"] == "support-suite.yaml"
    assert "/Users/example/project" not in render_json(run_only) + render_html(run_only)


def test_html_escapes_untrusted_values(sample_project, valid_suite, suites_dir):
    settings = Settings()
    scan_body = _scan_body(sample_project, settings)
    scan_body["scan"]["findings"][0]["model_id"] = "<script>alert(1)</script>"
    scan_body["scan"]["findings"][0]["value"] = "<script>alert(1)</script>"
    payload = build_report_payload(
        scan_body=scan_body,
        run_body=_run_body(valid_suite, suites_dir, settings),
        settings=settings,
    )
    html = render_html(payload)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_secrets_are_redacted_even_in_injected_fields(
    sample_project, valid_suite, suites_dir
):
    settings = Settings()
    scan_body = _scan_body(sample_project, settings)
    scan_body["scan"]["findings"][0]["snippet"] = 'MODEL = "gpt-4"  # sk-livekey0123456789abcdef'
    payload = build_report_payload(
        scan_body=scan_body,
        run_body=_run_body(valid_suite, suites_dir, settings),
        settings=settings,
    )
    assert "sk-livekey0123456789abcdef" not in render_json(payload)
    assert "sk-livekey0123456789abcdef" not in render_html(payload)


def test_outputs_can_be_excluded(sample_project, valid_suite, suites_dir):
    settings = Settings()
    settings.report.include_outputs = False
    payload = build_report_payload(
        scan_body=_scan_body(sample_project, settings),
        run_body=_run_body(valid_suite, suites_dir, settings),
        settings=settings,
    )
    for case in payload["migration"]["run"]["cases"]:
        assert case["candidate_output"] is None
        assert case["baseline_output"] is None
        if case["diff"]:
            assert case["diff"]["diff"] is None


def test_long_outputs_are_truncated(sample_project, valid_suite, suites_dir):
    settings = Settings()
    settings.report.max_output_chars = 40
    payload = build_report_payload(
        scan_body=None,
        run_body=_run_body(valid_suite, suites_dir, settings),
        settings=settings,
    )
    for case in payload["migration"]["run"]["cases"]:
        output = case["candidate_output"] or ""
        assert len(output) <= 40


def test_scan_only_and_run_only_payloads(sample_project, valid_suite, suites_dir):
    settings = Settings()
    scan_only = build_report_payload(
        scan_body=_scan_body(sample_project, settings), run_body=None, settings=settings
    )
    assert scan_only["migration"] is None
    assert render_html(scan_only)

    run_only = build_report_payload(
        scan_body=None,
        run_body=_run_body(valid_suite, suites_dir, settings),
        settings=settings,
    )
    assert run_only["scan"] is None
    assert "ticket-001-schema" in render_html(run_only)


def test_write_report_writes_both_artifacts(sample_project, valid_suite, suites_dir, tmp_path):
    payload = _payload(sample_project, valid_suite, suites_dir)
    html_path = tmp_path / "report.html"
    json_path = tmp_path / "report.json"
    artifact = write_report(payload, html_path=html_path, json_path=json_path)
    assert html_path.is_file() and json_path.is_file()
    assert artifact["html_path"] == str(html_path)
    assert artifact["json_path"] == str(json_path)
    assert artifact["scan_id"]
    assert artifact["run_id"]
    assert "<!doctype html>" in html_path.read_text(encoding="utf-8").lower()
    json.loads(json_path.read_text(encoding="utf-8"))


def test_write_report_refuses_overwrite(sample_project, valid_suite, suites_dir, tmp_path):
    payload = _payload(sample_project, valid_suite, suites_dir)
    html_path = tmp_path / "report.html"
    html_path.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        write_report(payload, html_path=html_path, json_path=None)


def test_empty_report_payload_is_safe():
    settings = Settings()
    payload = build_report_payload(scan_body=None, run_body=None, settings=settings)
    html = render_html(payload)
    assert "neither a scan nor a migration run" in html
