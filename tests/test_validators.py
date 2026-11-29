"""Deterministic validator behaviour (FR-08)."""

from __future__ import annotations

from modelshift.models import (
    ContainsValidator,
    ExactValidator,
    JsonSchemaValidator,
    JsonValidValidator,
    RegexValidator,
    RequiredFieldsValidator,
)
from modelshift.validators import (
    extract_json,
    first_failure_class,
    run_validators,
    validate_contains,
    validate_exact,
    validate_json_schema,
    validate_json_valid,
    validate_regex,
    validate_required_fields,
)

SIMPLE_SCHEMA = {
    "type": "object",
    "required": ["category"],
    "properties": {"category": {"type": "string"}},
}


def test_exact_match_and_options():
    assert validate_exact(ExactValidator(expected="OK"), "OK", None).status == "passed"
    assert validate_exact(ExactValidator(expected="OK"), "ok", None).status == "failed"
    assert (
        validate_exact(ExactValidator(expected="OK", case_sensitive=False), "ok", None).status
        == "passed"
    )
    assert (
        validate_exact(
            ExactValidator(expected="a  b", normalize_whitespace=True), "a b", None
        ).status
        == "passed"
    )


def test_contains():
    validator = ContainsValidator(value="on-call")
    assert validate_contains(validator, "reach the on-call engineer", None).status == "passed"
    assert validate_contains(validator, "reach the engineer", None).status == "failed"
    case_insensitive = ContainsValidator(value="ON-CALL", case_sensitive=False)
    assert validate_contains(case_insensitive, "on-call", None).status == "passed"


def test_regex_flags():
    validator = RegexValidator(pattern=r"escalat\w+", flags=["IGNORECASE"])
    result = validate_regex(validator, "Escalations happen fast", None)
    assert result.status == "passed"
    assert "Escalations" in result.message
    assert validate_regex(RegexValidator(pattern="^ok$"), "nope", None).status == "failed"


def test_required_fields_nested_paths():
    validator = RequiredFieldsValidator(fields=["category", "meta.owner"])
    output = '{"category": "billing", "meta": {"owner": "ops"}}'
    assert validate_required_fields(validator, output, None).status == "passed"

    missing = validate_required_fields(validator, '{"category": "billing"}', None)
    assert missing.status == "failed"
    assert "meta.owner" in missing.message

    empty = validate_required_fields(
        RequiredFieldsValidator(fields=["summary"]), '{"summary": "   "}', None
    )
    assert empty.status == "failed"
    assert "empty: summary" in empty.message


def test_required_fields_rejects_prose():
    result = validate_required_fields(
        RequiredFieldsValidator(fields=["category"]), "here you go", None
    )
    assert result.status == "failed"
    assert "not valid JSON" in result.message


def test_json_valid_and_code_fences():
    assert validate_json_valid(JsonValidValidator(), '{"a": 1}', None).status == "passed"
    fenced = '```json\n{"a": 1}\n```'
    assert validate_json_valid(JsonValidValidator(), fenced, None).status == "passed"
    assert (
        validate_json_valid(JsonValidValidator(allow_code_fence=False), fenced, None).status
        == "failed"
    )
    assert validate_json_valid(JsonValidValidator(), "", None).status == "failed"


def test_json_schema():
    validator = JsonSchemaValidator(definition=SIMPLE_SCHEMA)
    passed = validate_json_schema(validator, '{"category": "billing"}', None)
    assert passed.status == "passed"

    failed = validate_json_schema(validator, '{"category": 5}', None)
    assert failed.status == "failed"
    assert "category" in failed.message

    malformed = validate_json_schema(validator, "not json", None)
    assert malformed.status == "failed"
    assert "not valid JSON" in malformed.message


def test_run_validators_collects_results_in_order():
    validators = [
        ExactValidator(expected="OK"),
        ContainsValidator(value="missing"),
        JsonValidValidator(),
    ]
    results = run_validators(validators, "OK")
    assert [result.type for result in results] == ["exact", "contains", "json_valid"]
    assert [result.status for result in results] == ["passed", "failed", "failed"]
    assert first_failure_class(results) == "content_mismatch"  # first failure wins

    json_only = run_validators([JsonValidValidator()], "not json")
    assert first_failure_class(json_only) == "malformed_json"


def test_failure_class_precedence():
    results = run_validators([ExactValidator(expected="nope")], "OK")
    assert first_failure_class(results) == "content_mismatch"


def test_extract_json_messages():
    payload, error = extract_json('{"a": 1}')
    assert payload == {"a": 1}
    assert error is None

    payload, error = extract_json("{oops}")
    assert payload is None
    assert "not valid JSON" in error

    payload, error = extract_json("")
    assert payload is None
    assert error == "output is empty"
