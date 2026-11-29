"""CLI surface: commands, output formats and documented exit codes (FR-10)."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from modelshift.cli import app
from modelshift.exit_codes import (
    EXIT_LIFECYCLE,
    EXIT_OK,
    EXIT_REGRESSION,
    EXIT_USAGE,
)

runner = CliRunner()


def _output(result) -> str:
    parts = [
        getattr(result, "stdout", None),
        getattr(result, "stderr", None),
        getattr(result, "output", None),
    ]
    return "\n".join(part for part in parts if part)


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == EXIT_OK
    assert "ModelShift 1.0.0" in _output(result)


def test_help_documents_commands_and_exit_codes():
    result = runner.invoke(app, ["--help"])
    text = _output(result)
    assert result.exit_code == EXIT_OK
    for command in ("scan", "lifecycle", "test", "report"):
        assert command in text
    assert "Exit codes" in text
    assert str(EXIT_LIFECYCLE) in text
    assert str(EXIT_REGRESSION) in text


def test_scan_table_output(cli_state, sample_project):
    result = runner.invoke(app, [*cli_state, "scan", str(sample_project)])
    assert result.exit_code == EXIT_OK
    text = _output(result)
    assert "Files      : 10 scanned" in text
    assert "Findings   : 20 total" in text
    assert "gpt-4" in text


def test_scan_json_output(cli_state, sample_project, tmp_path):
    json_out = tmp_path / "scan.json"
    result = runner.invoke(
        app,
        [*cli_state, "scan", str(sample_project), "--format", "json", "--json-out", str(json_out)],
    )
    assert result.exit_code == EXIT_OK
    payload = json.loads(_output(result).split("JSON written")[0])
    assert payload["scan"]["stats"]["findings"] == 20
    assert json_out.is_file()
    assert json.loads(json_out.read_text(encoding="utf-8"))["scan"]["stats"]["findings"] == 20


def test_lifecycle_check_exit_codes(cli_state, sample_project):
    result = runner.invoke(app, [*cli_state, "lifecycle", "check", str(sample_project)])
    assert result.exit_code == EXIT_OK
    assert "Lifecycle warnings (11)" in _output(result)

    result = runner.invoke(
        app, [*cli_state, "lifecycle", "check", str(sample_project), "--ci"]
    )
    assert result.exit_code == EXIT_LIFECYCLE
    assert "CI policy failed" in _output(result)


def test_lifecycle_check_with_fixture_registry_has_no_critical_findings(
    cli_state, sample_project, fixtures_dir
):
    result = runner.invoke(
        app,
        [
            *cli_state,
            "lifecycle",
            "check",
            str(sample_project),
            "--ci",
            "--registry",
            str(fixtures_dir / "registries" / "test-registry.json"),
        ],
    )
    assert result.exit_code == EXIT_OK


def test_bad_format_is_a_usage_error(cli_state, sample_project):
    result = runner.invoke(
        app, [*cli_state, "scan", str(sample_project), "--format", "yaml"]
    )
    assert result.exit_code == EXIT_USAGE
    assert "must be one of" in _output(result)


def test_missing_path_is_a_usage_error(cli_state, tmp_path):
    result = runner.invoke(app, [*cli_state, "scan", str(tmp_path / "nope")])
    assert result.exit_code == EXIT_USAGE
    assert "does not exist" in _output(result)


def test_test_command_reports_and_exits_by_policy(cli_state, suites_dir):
    suite = str(suites_dir / "valid-suite.yaml")
    outputs = str(suites_dir / "candidate-outputs.json")
    result = runner.invoke(
        app,
        [*cli_state, "test", "--suite", suite, "--candidate", "gpt-4o-mini", "--outputs", outputs],
    )
    assert result.exit_code == EXIT_OK
    text = _output(result)
    assert "3 failed" in text
    assert "ticket-003-missing-field" in text

    result = runner.invoke(
        app,
        [
            *cli_state,
            "test",
            "--suite",
            suite,
            "--candidate",
            "gpt-4o-mini",
            "--outputs",
            outputs,
            "--ci",
        ],
    )
    assert result.exit_code == EXIT_REGRESSION
    assert "CI policy failed" in _output(result)


def test_clean_suite_passes_ci(cli_state, suites_dir):
    result = runner.invoke(
        app,
        [
            *cli_state,
            "test",
            "--suite",
            str(suites_dir / "clean-suite.yaml"),
            "--candidate",
            "candidate-model",
            "--ci",
        ],
    )
    assert result.exit_code == EXIT_OK
    assert "2 passed" in _output(result)


def test_invalid_manifest_is_a_usage_error(cli_state, suites_dir):
    result = runner.invoke(
        app,
        [
            *cli_state,
            "test",
            "--suite",
            str(suites_dir / "invalid-suite.yaml"),
            "--candidate",
            "candidate-model",
        ],
    )
    assert result.exit_code == EXIT_USAGE
    assert "case_id" in _output(result)


def test_live_without_api_key_is_a_usage_error(cli_state, suites_dir, monkeypatch):
    for name in ("MODELSHIFT_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    result = runner.invoke(
        app,
        [
            *cli_state,
            "test",
            "--suite",
            str(suites_dir / "clean-suite.yaml"),
            "--candidate",
            "candidate-model",
            "--live",
        ],
    )
    assert result.exit_code == EXIT_USAGE
    assert "API key" in _output(result)


def test_report_merges_scan_and_run(cli_state, sample_project, suites_dir, tmp_path):
    scan_result = runner.invoke(app, [*cli_state, "scan", str(sample_project)])
    assert scan_result.exit_code == EXIT_OK
    test_result = runner.invoke(
        app,
        [
            *cli_state,
            "test",
            "--suite",
            str(suites_dir / "valid-suite.yaml"),
            "--candidate",
            "gpt-4o-mini",
            "--outputs",
            str(suites_dir / "candidate-outputs.json"),
        ],
    )
    assert test_result.exit_code == EXIT_OK

    out = tmp_path / "report.html"
    result = runner.invoke(app, [*cli_state, "report", "--out", str(out)])
    assert result.exit_code == EXIT_OK, _output(result)
    assert out.is_file()
    json_path = out.with_suffix(".json")
    assert json_path.is_file()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["scan"]["stats"]["findings"] == 20
    assert payload["migration"]["run"]["summary"]["total"] == 6


def test_report_json_only(cli_state, sample_project, tmp_path):
    assert runner.invoke(app, [*cli_state, "scan", str(sample_project)]).exit_code == EXIT_OK
    out = tmp_path / "summary.json"
    result = runner.invoke(
        app, [*cli_state, "report", "--format", "json", "--out", str(out)]
    )
    assert result.exit_code == EXIT_OK
    assert out.is_file()
    assert not (tmp_path / "summary.html").exists()


def test_report_without_state_is_a_usage_error(cli_state, tmp_path):
    result = runner.invoke(
        app, [*cli_state, "report", "--out", str(tmp_path / "nothing.html")]
    )
    assert result.exit_code == EXIT_USAGE
    assert "nothing to report" in _output(result)


def test_report_unknown_run_id_is_a_usage_error(cli_state, tmp_path):
    result = runner.invoke(
        app, [*cli_state, "report", "--run", "missing-run", "--out", str(tmp_path / "x.html")]
    )
    assert result.exit_code == EXIT_USAGE
    assert "no stored run" in _output(result)


def test_lifecycle_refresh_offline_reports_failures(cli_state, fixtures_dir, tmp_path):
    out = tmp_path / "registry.json"
    result = runner.invoke(
        app,
        [
            *cli_state,
            "lifecycle",
            "refresh",
            "--registry",
            str(fixtures_dir / "registries" / "test-registry.json"),
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == EXIT_OK
    text = _output(result)
    assert "Failed sources" in text
    assert out.is_file()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["records"]
