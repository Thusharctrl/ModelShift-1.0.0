"""Migration suite execution: replay saved outputs or call a configured provider."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .adapters import HttpChatAdapter
from .compare import baseline_result, compare_outputs
from .errors import ManifestError
from .manifest import ResolvedCase, Suite
from .models import CaseResult, EvaluationRun, OutputRef
from .redact import redact
from .validators import first_failure_class, run_validators


@dataclass
class RecordedOutputs:
    """Candidate responses saved from an earlier run, used by offline replay."""

    mapping: dict[str, OutputRef] = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: Path | str) -> "RecordedOutputs":
        source = Path(path)
        if not source.is_file():
            raise ManifestError(f"recorded outputs file not found: {source}")
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ManifestError(f"cannot read recorded outputs {source}: {exc}") from exc
        if not isinstance(data, dict):
            raise ManifestError(
                f"recorded outputs {source} must be a JSON object keyed by case_id"
            )
        mapping: dict[str, OutputRef] = {}
        for case_id, entry in data.items():
            if isinstance(entry, str):
                mapping[case_id] = OutputRef(text=entry)
            elif isinstance(entry, dict):
                try:
                    mapping[case_id] = OutputRef.model_validate(entry)
                except Exception as exc:
                    raise ManifestError(
                        f"recorded output for case '{case_id}' is invalid: {exc}"
                    ) from exc
            else:
                raise ManifestError(
                    f"recorded output for case '{case_id}' must be a string or an object"
                )
        return cls(mapping=mapping)

    def get(self, case_id: str) -> OutputRef | None:
        return self.mapping.get(case_id)


def _resolve_output(
    resolved: ResolvedCase, recorded: RecordedOutputs | None
) -> tuple[str | None, str | None]:
    """Per-case saved output wins over the run-level recorded outputs file."""
    if resolved.candidate_error and resolved.candidate_text is None:
        return None, resolved.candidate_error
    if resolved.candidate_text is not None:
        return resolved.candidate_text, None
    if recorded is not None:
        entry = recorded.get(resolved.case_id)
        if entry is not None:
            if entry.error and entry.text is None and entry.path is None:
                return None, entry.error
            if entry.text is not None:
                return entry.text, None
    return None, None


def _case_parameters(suite: Suite, resolved: ResolvedCase) -> dict[str, Any]:
    parameters = dict(suite.manifest.defaults.parameters)
    parameters.update(resolved.case.parameters)
    return parameters


def _build_result(
    *,
    resolved: ResolvedCase,
    output: str | None,
    error: str | None,
    latency_ms: float | None,
    error_code: str | None,
) -> CaseResult:
    case = resolved.case
    baseline_text = resolved.baseline_text
    baseline_available = baseline_text is not None
    baseline_note = resolved.baseline_error

    if output is None:
        if error is not None:
            return CaseResult(
                case_id=case.case_id,
                status="error",
                failure_class=error_code or "provider_error",
                baseline_available=baseline_available,
                baseline_output=baseline_text,
                message=error,
                error_code=error_code or "provider_error",
                latency_ms=latency_ms,
            )
        if not case.validators and not baseline_available:
            reason = baseline_note or (
                "no candidate output, saved baseline or validator is available for this case"
            )
        else:
            reason = baseline_note or (
                "no candidate output was recorded for this case; nothing could be evaluated"
            )
        return CaseResult(
            case_id=case.case_id,
            status="not_comparable",
            failure_class="not_comparable",
            baseline_available=baseline_available,
            baseline_output=baseline_text,
            message=reason,
            latency_ms=latency_ms,
        )

    results = run_validators(case.validators, output)
    diff = None
    if baseline_available:
        results.append(baseline_result(baseline_text, output))
        diff = compare_outputs(baseline_text, output)

    failure_class = first_failure_class(results)
    failed = [result for result in results if result.status == "failed"]
    errored = [result for result in results if result.status == "error"]

    if errored:
        status: Literal["passed", "failed", "not_comparable", "error"] = "error"
        message = "one or more validators could not run"
        failure_class = failure_class or "validator_error"
    elif failed:
        status = "failed"
        message = f"{len(failed)} validator(s) failed: " + ", ".join(
            result.validator for result in failed
        )
    elif not results:
        status = "not_comparable"
        message = baseline_note or "no validator or baseline was available for this case"
        failure_class = "not_comparable"
    else:
        status = "passed"
        message = "all configured checks passed"
        failure_class = None

    return CaseResult(
        case_id=case.case_id,
        status=status,
        validators=results,
        failure_class=failure_class,
        baseline_available=baseline_available,
        candidate_output=output,
        baseline_output=baseline_text,
        diff=diff,
        latency_ms=latency_ms,
        message=message,
        error_code=error_code,
    )


def _summarize(cases: list[CaseResult]) -> dict[str, Any]:
    total = len(cases)
    passed = sum(1 for case in cases if case.status == "passed")
    failed = sum(1 for case in cases if case.status == "failed")
    errored = sum(1 for case in cases if case.status == "error")
    not_comparable = sum(1 for case in cases if case.status == "not_comparable")
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "errors": errored,
        "not_comparable": not_comparable,
        "regression_rate": round((failed + errored) / total, 4) if total else 0.0,
    }


def run_suite(
    suite: Suite,
    *,
    candidate: str,
    incumbent: str | None = None,
    mode: Literal["offline", "live"] = "offline",
    adapter: HttpChatAdapter | None = None,
    recorded: RecordedOutputs | None = None,
    max_requests: int = 20,
    redact_outputs: bool = True,
) -> EvaluationRun:
    """Evaluate every case once against the candidate model."""
    if mode == "live" and adapter is None:
        raise ManifestError("live mode needs a configured provider adapter")
    started = datetime.now(timezone.utc)
    notes: list[str] = []
    results: list[CaseResult] = []
    request_count = 0

    if mode == "offline":
        notes.append(
            "Offline replay: no model provider was called. Candidate outputs came from "
            "saved responses."
        )
    else:
        notes.append(
            "Live run: the selected test inputs were sent to the configured provider. "
            "Request count and latency are recorded; provider pricing is not modelled, so "
            "no cost estimate is produced."
        )

    for resolved in suite.cases:
        latency: float | None = None
        error_code: str | None = None
        error: str | None = None
        output: str | None = None

        if mode == "live":
            if request_count >= max_requests:
                results.append(
                    CaseResult(
                        case_id=resolved.case_id,
                        status="error",
                        failure_class="request_cap_reached",
                        error_code="request_cap_reached",
                        message=(
                            f"request cap of {max_requests} reached; this case was not sent"
                        ),
                    )
                )
                continue
            assert adapter is not None
            request_count += 1
            response = adapter.complete(
                candidate, resolved.messages(), _case_parameters(suite, resolved)
            )
            output = response.text
            error = response.error
            error_code = response.error_code
            latency = response.latency_ms
        else:
            output, error = _resolve_output(resolved, recorded)
            if error:
                error_code = "recorded_error"

        result = _build_result(
            resolved=resolved,
            output=output,
            error=error,
            latency_ms=latency,
            error_code=error_code,
        )
        if redact_outputs:
            result.candidate_output = redact(result.candidate_output)
            result.baseline_output = redact(result.baseline_output)
            if result.diff is not None:
                result.diff.diff = redact(result.diff.diff)
        results.append(result)

    summary = _summarize(results)
    if summary["failed"] or summary["errors"]:
        status: Literal["passed", "failed", "inconclusive", "error"] = "failed"
    elif summary["not_comparable"]:
        status = "inconclusive"
    else:
        status = "passed"
    if summary["not_comparable"] and status == "failed":
        notes.append(
            f"{summary['not_comparable']} case(s) were not comparable; their absence of "
            "failure is not a pass."
        )

    finished = datetime.now(timezone.utc)
    return EvaluationRun(
        run_id=uuid.uuid4().hex[:12],
        suite_id=suite.suite_id,
        suite_hash=suite.sha256,
        mode=mode,
        incumbent_id=incumbent,
        candidate_id=candidate,
        parameters=dict(suite.manifest.defaults.parameters),
        started_at=started,
        finished_at=finished,
        request_count=request_count,
        cost_estimate_usd=None,
        status=status,
        cases=results,
        summary=summary,
        notes=notes,
    )


def run_duration_ms(run: EvaluationRun) -> float:
    if run.finished_at is None:
        return 0.0
    return round((run.finished_at - run.started_at).total_seconds() * 1000, 1)


__all__ = ["RecordedOutputs", "run_duration_ms", "run_suite"]
