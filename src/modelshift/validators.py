"""Deterministic validators (FR-08). No model, judge or network call is involved."""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError

from .models import (
    ContainsValidator,
    ExactValidator,
    JsonSchemaValidator,
    JsonValidValidator,
    RegexValidator,
    RequiredFieldsValidator,
    ValidatorResult,
)

_JSON_FENCE_RE = re.compile(r"^\s*```(?:json|JSON)?\s*(.*?)\s*```\s*$", re.DOTALL)
_REGEX_FLAGS = {
    "IGNORECASE": re.IGNORECASE,
    "MULTILINE": re.MULTILINE,
    "DOTALL": re.DOTALL,
}


def _preview(value: Any, limit: int = 300) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def extract_json(text: str | None, *, allow_code_fence: bool = True) -> tuple[Any, str | None]:
    """Parse model output as JSON, optionally unwrapping a Markdown code fence."""
    if text is None or not text.strip():
        return None, "output is empty"
    candidate = text.strip()
    if allow_code_fence:
        match = _JSON_FENCE_RE.match(candidate)
        if match:
            candidate = match.group(1).strip()
    try:
        return json.loads(candidate), None
    except json.JSONDecodeError as exc:
        return None, f"output is not valid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno})"


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def validate_exact(
    validator: ExactValidator, output: str, _: str | None
) -> ValidatorResult:
    expected, actual = validator.expected, output
    if validator.normalize_whitespace:
        expected, actual = _normalize_whitespace(expected), _normalize_whitespace(actual)
    if not validator.case_sensitive:
        expected, actual = expected.lower(), actual.lower()
    passed = expected == actual
    return ValidatorResult(
        validator=validator.name or "exact",
        type="exact",
        status="passed" if passed else "failed",
        message="output matches the expected value" if passed else "output differs from the expected value",
        expected=_preview(validator.expected),
        actual=_preview(output),
    )


def validate_contains(
    validator: ContainsValidator, output: str, _: str | None
) -> ValidatorResult:
    haystack, needle = output, validator.value
    if not validator.case_sensitive:
        haystack, needle = haystack.lower(), needle.lower()
    passed = needle in haystack
    return ValidatorResult(
        validator=validator.name or "contains",
        type="contains",
        status="passed" if passed else "failed",
        message=f"output {'contains' if passed else 'does not contain'} {validator.value!r}",
        expected=validator.value,
    )


def validate_regex(validator: RegexValidator, output: str, _: str | None) -> ValidatorResult:
    flags = 0
    for name in validator.flags:
        flags |= _REGEX_FLAGS[name]
    match = re.search(validator.pattern, output, flags)
    passed = match is not None
    return ValidatorResult(
        validator=validator.name or "regex",
        type="regex",
        status="passed" if passed else "failed",
        message=(
            f"pattern matched: {_preview(match.group(0), 120)!r}"
            if match
            else "pattern did not match the output"
        ),
        expected=validator.pattern,
        actual=None if match else _preview(output),
    )


def _lookup_field(payload: Any, dotted: str) -> tuple[bool, Any]:
    current = payload
    for part in dotted.split("."):
        if isinstance(current, dict):
            if part not in current:
                return False, None
            current = current[part]
        elif isinstance(current, list):
            if not part.isdigit() or int(part) >= len(current):
                return False, None
            current = current[int(part)]
        else:
            return False, None
    return True, current


def validate_required_fields(
    validator: RequiredFieldsValidator, output: str, _: str | None
) -> ValidatorResult:
    payload, error = extract_json(output)
    if error is not None:
        return ValidatorResult(
            validator=validator.name or "required_fields",
            type="required_fields",
            status="failed",
            message=f"cannot check required fields: {error}",
            expected=", ".join(validator.fields),
        )
    missing: list[str] = []
    empty: list[str] = []
    for field_name in validator.fields:
        present, value = _lookup_field(payload, field_name)
        if not present or value is None:
            missing.append(field_name)
        elif isinstance(value, str) and not value.strip() and not validator.allow_empty_string:
            empty.append(field_name)
    problems: list[str] = []
    if missing:
        problems.append("missing: " + ", ".join(missing))
    if empty:
        problems.append("empty: " + ", ".join(empty))
    passed = not problems
    return ValidatorResult(
        validator=validator.name or "required_fields",
        type="required_fields",
        status="passed" if passed else "failed",
        message="all required fields are present" if passed else "; ".join(problems),
        expected=", ".join(validator.fields),
    )


def validate_json_valid(
    validator: JsonValidValidator, output: str, _: str | None
) -> ValidatorResult:
    payload, error = extract_json(output, allow_code_fence=validator.allow_code_fence)
    passed = error is None
    return ValidatorResult(
        validator=validator.name or "json_valid",
        type="json_valid",
        status="passed" if passed else "failed",
        message="output is valid JSON" if passed else str(error),
        actual=None if passed else _preview(output),
    )


def _schema_error_summary(errors: Iterable[JsonSchemaValidationError]) -> str:
    parts: list[str] = []
    for error in list(errors)[:3]:
        location = "/".join(str(part) for part in error.absolute_path) or "(root)"
        parts.append(f"{location}: {error.message}")
    return "; ".join(parts)


def validate_json_schema(
    validator: JsonSchemaValidator, output: str, _: str | None
) -> ValidatorResult:
    payload, error = extract_json(output, allow_code_fence=validator.allow_code_fence)
    if error is not None:
        return ValidatorResult(
            validator=validator.name or "json_schema",
            type="json_schema",
            status="failed",
            message=f"cannot apply JSON Schema: {error}",
            expected=str(validator.schema_path or "inline schema"),
        )
    schema = validator.definition or {}
    checker = Draft202012Validator(schema)
    errors = sorted(checker.iter_errors(payload), key=lambda item: list(item.absolute_path))
    passed = not errors
    return ValidatorResult(
        validator=validator.name or "json_schema",
        type="json_schema",
        status="passed" if passed else "failed",
        message="output satisfies the schema" if passed else _schema_error_summary(errors),
        expected=str(validator.schema_path or "inline schema"),
    )


_VALIDATOR_HANDLERS = {
    "exact": validate_exact,
    "contains": validate_contains,
    "regex": validate_regex,
    "required_fields": validate_required_fields,
    "json_valid": validate_json_valid,
    "json_schema": validate_json_schema,
}

FAILURE_CLASS_BY_TYPE = {
    "exact": "content_mismatch",
    "contains": "content_mismatch",
    "regex": "content_mismatch",
    "required_fields": "missing_required_field",
    "json_valid": "malformed_json",
    "json_schema": "schema_violation",
    "baseline_match": "baseline_mismatch",
}


def run_validators(case_validators: Iterable[Any], output: str) -> list[ValidatorResult]:
    """Run every declared validator against a candidate output."""
    results: list[ValidatorResult] = []
    for validator in case_validators:
        handler = _VALIDATOR_HANDLERS[validator.type]
        try:
            results.append(handler(validator, output, None))
        except Exception as exc:  # a validator must never take the run down
            results.append(
                ValidatorResult(
                    validator=getattr(validator, "name", None) or validator.type,
                    type=validator.type,
                    status="error",
                    message=f"validator crashed: {exc}",
                )
            )
    return results


def first_failure_class(results: Iterable[ValidatorResult]) -> str | None:
    for result in results:
        if result.status == "failed":
            # Any check that needed JSON but received prose or nothing is a malformed
            # output, whichever validator noticed it first.
            if "not valid JSON" in result.message or "output is empty" in result.message:
                return "malformed_json"
            return FAILURE_CLASS_BY_TYPE.get(result.type, "validator_failed")
        if result.status == "error":
            return "validator_error"
    return None


__all__ = [
    "FAILURE_CLASS_BY_TYPE",
    "extract_json",
    "first_failure_class",
    "run_validators",
]
