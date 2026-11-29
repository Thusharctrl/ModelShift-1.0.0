"""Scanner behaviour: fixtures, negative cases, exclusions, safety and redaction."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from modelshift.models import Provider, ReviewState
from modelshift.scanner import scan_python, scan_repository, scan_text
from modelshift.settings import Settings


def _serialised(scan) -> list[dict]:
    return [
        {
            "path": finding.path,
            "line": finding.line,
            "model_id": finding.model_id,
            "value": finding.value,
            "detection_type": finding.detection_type,
            "provider": finding.provider.value,
            "review_state": finding.review_state.value,
        }
        for finding in scan.findings
    ]


def test_scan_matches_fixture_ground_truth(sample_project, expected_findings):
    scan = scan_repository(sample_project, Settings())
    assert _serialised(scan) == expected_findings["findings"]
    assert scan.stats.findings == len(expected_findings["findings"])
    assert scan.stats.files_scanned == expected_findings["files_scanned"]
    assert scan.stats.duration_ms >= 0


def test_skip_reasons_match_fixture(sample_project, expected_findings):
    scan = scan_repository(sample_project, Settings())
    assert scan.skipped_reasons == expected_findings["skipped_reasons"]
    assert any("notes.md" in example for example in scan.skipped_examples)
    assert "notes.md" in scan.unsupported_files


def test_secret_and_vendor_files_are_never_read(sample_project, expected_findings):
    scan = scan_repository(sample_project, Settings())
    scanned = json.dumps(scan.model_dump(mode="json"))
    for path in expected_findings["never_scanned_paths"]:
        assert all(finding.path != path for finding in scan.findings)
    # The synthetic key in .env must not appear anywhere in the result payload.
    assert "should-never-be-scanned" not in scanned
    assert scan.skipped_reasons["secret-bearing file"] == 1


def test_negative_fixture_produces_no_findings(sample_project):
    scan = scan_repository(sample_project, Settings())
    assert [finding for finding in scan.findings if finding.path == "app/negatives.py"] == []
    text = (sample_project / "app" / "negatives.py").read_text(encoding="utf-8")
    findings, notices = scan_python(text, "app/negatives.py")
    assert findings == []
    assert notices == []


def test_unresolved_dynamic_reference_is_not_guessed(sample_project):
    scan = scan_repository(sample_project, Settings())
    dynamic = [f for f in scan.findings if f.path == "app/dynamic.py"]
    unresolved = [f for f in dynamic if f.review_state is ReviewState.unresolved]
    assert len(unresolved) == 2
    assert all(finding.model_id is None for finding in unresolved)
    assert all(finding.confidence.value == "low" for finding in unresolved)
    candidates = [f for f in dynamic if f.review_state is ReviewState.review_candidate]
    assert {finding.model_id for finding in candidates} == {"gpt-4o-mini"}


def test_token_pass_catches_model_dict_assignment(sample_project):
    scan = scan_repository(sample_project, Settings())
    runtime = [f for f in scan.findings if f.path == "app/runtime_config.py"]
    assert any(
        finding.detection_type == "string_literal" and finding.model_id == "gpt-4o-mini"
        for finding in runtime
    )
    assert any(finding.review_state is ReviewState.unresolved for finding in runtime)


def test_gemini_positional_argument(sample_project):
    scan = scan_repository(sample_project, Settings())
    findings = [f for f in scan.findings if f.path == "app/gemini_client.py"]
    assert len(findings) == 1
    assert findings[0].model_id == "gemini-1.0-pro"
    assert findings[0].detection_type == "positional_model_arg"
    assert findings[0].provider is Provider.google


def test_python_scanner_ignores_comments_and_prose():
    source = (
        '"""A model: gpt-4 mention in a docstring must not count."""\n'
        "NOTE = 'gpt-4 is a family, not a single model'\n"
        "# model = 'gpt-4'\n"
    )
    findings, _ = scan_python(source, "prose.py")
    assert findings == []


def test_python_scanner_handles_syntax_error():
    findings, notices = scan_text("def broken(:\n    pass\n", "broken.py", "python")
    assert findings == []
    assert any("syntax error" in notice for notice in notices)


def test_include_and_exclude_patterns(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "service.py").write_text('MODEL = "gpt-4o"\n', encoding="utf-8")
    (tmp_path / "other.py").write_text('MODEL = "gpt-4o-mini"\n', encoding="utf-8")

    settings = Settings()
    settings.scan.include = ["app/*"]
    scan = scan_repository(tmp_path, settings)
    assert {finding.path for finding in scan.findings} == {"app/service.py"}

    settings = Settings()
    settings.scan.exclude = ["app/*"]
    scan = scan_repository(tmp_path, settings)
    assert {finding.path for finding in scan.findings} == {"other.py"}


def test_large_and_binary_files_are_skipped(tmp_path):
    (tmp_path / "big.py").write_text('MODEL = "gpt-4o"\n' * 20, encoding="utf-8")
    (tmp_path / "binary.py").write_bytes(b'MODEL = "gpt-4o"\x00\x00')
    settings = Settings()
    settings.scan.max_file_bytes = 60
    scan = scan_repository(tmp_path, settings)
    assert scan.stats.files_scanned == 0
    assert scan.skipped_reasons.get("file too large") == 1
    assert scan.skipped_reasons.get("binary or undecodable") == 1


def test_scanner_never_executes_project_code(tmp_path):
    marker = tmp_path / "executed.txt"
    project = tmp_path / "project"
    project.mkdir()
    (project / "danger.py").write_text(
        f"open({str(marker)!r}, 'w').write('executed')\n"
        'import subprocess\n'
        "subprocess.run(['echo', 'x'], check=False)\n"
        'MODEL = "gpt-4o"\n',
        encoding="utf-8",
    )
    scan = scan_repository(project, Settings())
    assert not marker.exists()
    assert any(finding.model_id == "gpt-4o" for finding in scan.findings)


def test_secret_in_snippet_is_redacted(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "leaky.py").write_text(
        'MODEL = "gpt-4"  # token=sk-abcdef0123456789abcdef\n', encoding="utf-8"
    )
    scan = scan_repository(project, Settings())
    assert scan.findings
    snippet = scan.findings[0].snippet or ""
    assert "sk-abcdef0123456789abcdef" not in snippet
    assert "[REDACTED]" in snippet


def test_scan_requires_a_directory(tmp_path):
    from modelshift.errors import UsageError

    with pytest.raises(UsageError):
        scan_repository(tmp_path / "missing", Settings())
    file_path = tmp_path / "file.py"
    file_path.write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(UsageError):
        scan_repository(file_path, Settings())


def test_env_example_can_be_disabled(tmp_path):
    (tmp_path / ".env.example").write_text("OPENAI_MODEL=gpt-4o\n", encoding="utf-8")
    settings = Settings()
    settings.scan.allow_env_example = False
    scan = scan_repository(tmp_path, settings)
    assert scan.findings == []
    assert "unsupported file type" in scan.skipped_reasons


def test_symlinked_external_file_is_not_read_by_default(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text('MODEL = "gpt-4"\n', encoding="utf-8")
    (project / "outside.py").symlink_to(outside)
    scan = scan_repository(project, Settings())
    assert scan.findings == []
    assert scan.skipped_reasons["symlink (following disabled)"] == 1


def test_symlinked_directory_and_loop_are_safe(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "leak.py").write_text('MODEL = "gpt-4"\n', encoding="utf-8")
    (project / "outside").symlink_to(outside, target_is_directory=True)
    (project / "loop").symlink_to(project, target_is_directory=True)
    assert scan_repository(project, Settings()).findings == []
    settings = Settings()
    settings.scan.follow_symlinks = True
    scan = scan_repository(project, settings)
    assert [f.model_id for f in scan.findings] == ["gpt-4"]
