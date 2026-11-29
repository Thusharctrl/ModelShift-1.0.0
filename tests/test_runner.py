"""Offline replay, live adapter wiring and per-case result classification."""

from __future__ import annotations

import json

import pytest

from modelshift.adapters import AdapterResponse
from modelshift.errors import ManifestError
from modelshift.models import OutputRef
from modelshift.runner import RecordedOutputs, run_suite


class FakeAdapter:
    def __init__(self, response: AdapterResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, list[str], dict]] = []

    def complete(self, model_id, messages, parameters):
        self.calls.append((model_id, [message.content for message in messages], parameters))
        return self.response


def _by_id(run):
    return {case.case_id: case for case in run.cases}


def test_offline_run_classifies_every_case(valid_suite, suites_dir):
    recorded = RecordedOutputs.from_file(suites_dir / "candidate-outputs.json")
    run = run_suite(valid_suite, candidate="gpt-4o-mini", incumbent="gpt-4", recorded=recorded)
    cases = _by_id(run)

    assert cases["ticket-001-schema"].status == "passed"
    assert cases["ticket-001-schema"].diff.kind == "json"
    assert cases["ticket-001-schema"].diff.changed_lines == 0
    assert cases["ticket-001-schema"].diff.diff is None

    assert cases["ticket-002-exact"].status == "passed"
    assert cases["ticket-002-exact"].baseline_available is False

    missing = cases["ticket-003-missing-field"]
    assert missing.status == "failed"
    assert missing.failure_class == "missing_required_field"
    assert any("priority" in result.message for result in missing.validators)
    assert missing.diff.kind == "json"

    changed = cases["ticket-004-contains"]
    assert changed.status == "failed"
    assert changed.failure_class == "baseline_mismatch"
    assert changed.diff.kind == "text"
    assert changed.diff.changed_lines > 0

    not_comparable = cases["ticket-005-no-baseline"]
    assert not_comparable.status == "not_comparable"
    assert not_comparable.failure_class == "not_comparable"

    malformed = cases["ticket-006-malformed-json"]
    assert malformed.status == "failed"
    assert malformed.failure_class == "malformed_json"

    assert run.summary == {
        "total": 6,
        "passed": 2,
        "failed": 3,
        "errors": 0,
        "not_comparable": 1,
        "regression_rate": 0.5,
    }
    assert run.status == "failed"
    assert run.mode == "offline"
    assert run.request_count == 0
    assert run.suite_hash == valid_suite.sha256
    assert any("no model provider was called" in note for note in run.notes)


def test_clean_suite_passes(clean_suite):
    run = run_suite(clean_suite, candidate="candidate-model")
    assert run.status == "passed"
    assert run.summary["passed"] == 2
    assert all(case.status == "passed" for case in run.cases)


def test_missing_outputs_make_cases_not_comparable(valid_suite):
    run = run_suite(valid_suite, candidate="candidate-model")
    cases = _by_id(run)
    assert cases["ticket-002-exact"].status == "passed"  # inline saved output
    assert cases["ticket-001-schema"].status == "not_comparable"
    assert run.status == "inconclusive"
    assert run.summary["not_comparable"] == 5


def test_recorded_error_is_stored_as_error(valid_suite):
    recorded = RecordedOutputs(
        mapping={"ticket-001-schema": OutputRef(error="provider rate limit (HTTP 429)")}
    )
    run = run_suite(valid_suite, candidate="candidate-model", recorded=recorded)
    case = _by_id(run)["ticket-001-schema"]
    assert case.status == "error"
    assert case.error_code == "recorded_error"
    assert case.failure_class == "recorded_error"
    assert "rate limit" in case.message


def test_empty_candidate_output_fails_json_checks(valid_suite):
    recorded = RecordedOutputs(mapping={"ticket-001-schema": OutputRef(text="")})
    run = run_suite(valid_suite, candidate="candidate-model", recorded=recorded)
    case = _by_id(run)["ticket-001-schema"]
    assert case.status == "failed"
    assert case.failure_class == "malformed_json"


def test_live_run_uses_adapter_and_parameters(valid_suite):
    adapter = FakeAdapter(AdapterResponse(text='{"category": "billing"}'))
    run = run_suite(valid_suite, candidate="candidate-model", mode="live", adapter=adapter)
    assert run.mode == "live"
    assert run.request_count == len(valid_suite.cases)
    model_id, messages, parameters = adapter.calls[0]
    assert model_id == "candidate-model"
    assert parameters["temperature"] == 0
    assert messages and "Classify" in messages[0]
    assert any(case.status in {"failed", "passed"} for case in run.cases)


def test_live_run_respects_request_cap(valid_suite):
    adapter = FakeAdapter(AdapterResponse(text="OK"))
    run = run_suite(
        valid_suite,
        candidate="candidate-model",
        mode="live",
        adapter=adapter,
        max_requests=2,
    )
    assert run.request_count == 2
    assert len(adapter.calls) == 2
    assert run.summary["errors"] == 4
    assert all(case.error_code == "request_cap_reached" for case in run.cases[2:])


def test_live_transport_error_is_recorded(valid_suite):
    adapter = FakeAdapter(AdapterResponse(error="request timed out", error_code="timeout"))
    run = run_suite(valid_suite, candidate="candidate-model", mode="live", adapter=adapter)
    case = run.cases[0]
    assert case.status == "error"
    assert case.error_code == "timeout"
    assert case.failure_class == "timeout"


def test_live_mode_requires_adapter(valid_suite):
    with pytest.raises(ManifestError):
        run_suite(valid_suite, candidate="candidate-model", mode="live")


def test_candidate_output_is_redacted(valid_suite):
    recorded = RecordedOutputs(
        mapping={
            "ticket-006-malformed-json": OutputRef(
                text='{"category": "billing", "leak": "sk-abcdef0123456789abcd"}'
            )
        }
    )
    run = run_suite(valid_suite, candidate="candidate-model", recorded=recorded)
    case = _by_id(run)["ticket-006-malformed-json"]
    assert "sk-abcdef0123456789abcd" not in (case.candidate_output or "")
    assert "[REDACTED]" in (case.candidate_output or "")


def test_recorded_outputs_resource_validation(tmp_path):
    bad = tmp_path / "outputs.json"
    bad.write_text(json.dumps({"case": 5}), encoding="utf-8")
    with pytest.raises(ManifestError):
        RecordedOutputs.from_file(bad)

    missing = tmp_path / "nope.json"
    with pytest.raises(ManifestError):
        RecordedOutputs.from_file(missing)

    good = tmp_path / "good.json"
    good.write_text(json.dumps({"a": "text", "b": {"error": "boom"}}), encoding="utf-8")
    recorded = RecordedOutputs.from_file(good)
    assert recorded.get("a").text == "text"
    assert recorded.get("b").error == "boom"
