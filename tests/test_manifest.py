"""Migration suite manifest validation and resolution (FR-06)."""

from __future__ import annotations

import json

import pytest

from modelshift.errors import ManifestError
from modelshift.manifest import load_suite

VALID_CASE = """
  - case_id: case-1
    input: "say ok"
    validators:
      - type: exact
        expected: "OK"
"""


def _suite(tmp_path, body: str, name: str = "suite.yaml"):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return load_suite(path)


def test_valid_suite_resolves_baselines_and_schemas(valid_suite):
    assert valid_suite.suite_id == "sample-migration-suite"
    assert len(valid_suite.cases) == 6
    assert len(valid_suite.sha256) == 16
    first = valid_suite.cases[0]
    assert first.baseline_text is not None
    assert '"category": "billing"' in first.baseline_text
    schema_validator = first.case.validators[0]
    assert schema_validator.type == "json_schema"
    assert "required" in schema_validator.definition
    assert first.case.parameters == {}


def test_suite_hash_is_stable_and_content_sensitive(valid_suite):
    again = load_suite(valid_suite.path)
    assert again.sha256 == valid_suite.sha256


def test_invalid_suite_reports_case_and_field(fixtures_dir):
    with pytest.raises(ManifestError) as excinfo:
        load_suite(fixtures_dir / "suites" / "invalid-suite.yaml")
    message = str(excinfo.value)
    assert "case[0]" in message
    assert "case_id" in message
    assert "Field required" in message


def test_case_without_checks_is_rejected(tmp_path):
    body = (
        "suite_version: 1\nsuite_id: unchecked\ncases:\n"
        "  - case_id: case-1\n"
        '    input: "hello"\n'
    )
    with pytest.raises(ManifestError, match="at least one validator"):
        _suite(tmp_path, body)


def test_duplicate_case_ids_are_rejected(tmp_path):
    body = "suite_version: 1\nsuite_id: dup\ncases:\n" + VALID_CASE + VALID_CASE
    with pytest.raises(ManifestError, match="duplicate case_id"):
        _suite(tmp_path, body)


def test_missing_baseline_file_is_rejected(tmp_path):
    body = (
        "suite_version: 1\nsuite_id: missing-baseline\ncases:\n"
        "  - case_id: case-1\n"
        '    input: "hello"\n'
        "    baseline:\n"
        "      path: baselines/nope.json\n"
        "    validators:\n"
        "      - type: json_valid\n"
    )
    with pytest.raises(ManifestError, match="baseline path does not exist"):
        _suite(tmp_path, body)


def test_invalid_regex_is_rejected(tmp_path):
    body = (
        "suite_version: 1\nsuite_id: bad-regex\ncases:\n"
        "  - case_id: case-1\n"
        '    input: "hello"\n'
        "    validators:\n"
        "      - type: regex\n"
        '        pattern: "(unclosed"\n'
    )
    with pytest.raises(ManifestError, match="invalid regex"):
        _suite(tmp_path, body)


def test_invalid_json_schema_is_rejected(tmp_path):
    schema = tmp_path / "schema.json"
    schema.write_text('{"type": "not-a-real-type"}', encoding="utf-8")
    body = (
        "suite_version: 1\nsuite_id: bad-schema\ncases:\n"
        "  - case_id: case-1\n"
        '    input: "hello"\n'
        "    validators:\n"
        "      - type: json_schema\n"
        "        schema_path: schema.json\n"
    )
    with pytest.raises(ManifestError, match="JSON Schema"):
        _suite(tmp_path, body)


def test_schema_path_and_inline_schema_conflict(tmp_path):
    body = (
        "suite_version: 1\nsuite_id: both\ncases:\n"
        "  - case_id: case-1\n"
        '    input: "hello"\n'
        "    validators:\n"
        "      - type: json_schema\n"
        "        schema_path: schema.json\n"
        "        schema:\n"
        "          type: object\n"
    )
    with pytest.raises(ManifestError, match="not both"):
        _suite(tmp_path, body)


def test_empty_suite_is_rejected(tmp_path):
    with pytest.raises(ManifestError, match="no cases"):
        _suite(tmp_path, "suite_version: 1\nsuite_id: empty\ncases: []\n")


def test_json_manifest_is_supported(tmp_path):
    payload = {
        "suite_version": 1,
        "suite_id": "json-suite",
        "cases": [
            {
                "case_id": "case-1",
                "input": "say ok",
                "validators": [{"type": "exact", "expected": "OK"}],
            }
        ],
    }
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    suite = load_suite(path)
    assert suite.suite_id == "json-suite"


def test_expected_output_is_used_as_baseline(tmp_path):
    body = (
        "suite_version: 1\nsuite_id: expected\ncases:\n"
        "  - case_id: case-1\n"
        '    input: "say ok"\n'
        "    expected_output:\n"
        '      text: "OK"\n'
        "    validators:\n"
        "      - type: exact\n"
        '        expected: "OK"\n'
    )
    suite = _suite(tmp_path, body)
    assert suite.cases[0].baseline_text == "OK"


def test_unknown_fields_are_rejected(tmp_path):
    body = (
        "suite_version: 1\nsuite_id: extra\ncases:\n"
        "  - case_id: case-1\n"
        '    input: "say ok"\n'
        "    unexpected: true\n"
    )
    with pytest.raises(ManifestError, match="unexpected"):
        _suite(tmp_path, body)


def test_missing_suite_file(tmp_path):
    with pytest.raises(ManifestError, match="not found"):
        load_suite(tmp_path / "nope.yaml")


@pytest.mark.parametrize("reference", ["../outside.txt", "/tmp/outside.txt"])
def test_artifact_paths_cannot_escape_suite_directory(tmp_path, reference):
    body = (
        "suite_version: 1\nsuite_id: escape\ncases:\n"
        "  - case_id: case-1\n    input: hello\n"
        f"    baseline:\n      path: {reference}\n"
        "    validators:\n      - type: json_valid\n"
    )
    with pytest.raises(
        ManifestError, match="(?:must be relative to|escapes) the suite directory"
    ):
        _suite(tmp_path, body)


def test_symlinked_artifact_cannot_escape_suite_directory(tmp_path):
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (tmp_path / "baseline.txt").symlink_to(outside)
    body = (
        "suite_version: 1\nsuite_id: escape-link\ncases:\n"
        "  - case_id: case-1\n    input: hello\n"
        "    baseline:\n      path: baseline.txt\n"
        "    validators:\n      - type: json_valid\n"
    )
    with pytest.raises(ManifestError, match="escapes the suite directory"):
        _suite(tmp_path, body)
