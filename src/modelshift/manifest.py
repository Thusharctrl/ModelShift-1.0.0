"""Migration suite manifest loading and validation (FR-06)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from jsonschema.validators import validator_for

from .errors import ManifestError
from .models import CaseMessage, JsonSchemaValidator, RegexValidator, TestCase


def _safe_suite_path(raw_path: str, base_dir: Path, label: str) -> Path:
    """Resolve a suite-owned reference without allowing an escape via ``..`` or links."""
    supplied = Path(raw_path).expanduser()
    if supplied.is_absolute():
        raise ManifestError(f"{label} must be relative to the suite directory: {raw_path}")
    base = base_dir.resolve()
    candidate = (base / supplied).resolve(strict=False)
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise ManifestError(f"{label} escapes the suite directory: {raw_path}") from exc
    return candidate


class SuiteDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parameters: dict[str, Any] = Field(default_factory=dict)


class SuiteManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite_version: Literal[1] = 1
    suite_id: str
    description: str | None = None
    defaults: SuiteDefaults = Field(default_factory=SuiteDefaults)
    cases: list[TestCase]

    @property
    def case_ids(self) -> list[str]:
        return [case.case_id for case in self.cases]


@dataclass
class ResolvedCase:
    """A manifest case with every file reference read from disk."""

    case: TestCase
    baseline_text: str | None = None
    baseline_error: str | None = None
    candidate_text: str | None = None
    candidate_error: str | None = None

    @property
    def case_id(self) -> str:
        return self.case.case_id

    def messages(self) -> list[CaseMessage]:
        if self.case.messages:
            return list(self.case.messages)
        return [CaseMessage(role="user", content=self.case.input or "")]


@dataclass
class Suite:
    manifest: SuiteManifest
    path: Path
    base_dir: Path
    sha256: str
    cases: list[ResolvedCase] = field(default_factory=list)

    @property
    def suite_id(self) -> str:
        return self.manifest.suite_id


def _format_validation_error(exc: ValidationError, raw: Any) -> str:
    lines: list[str] = []
    for error in exc.errors()[:10]:
        location = list(error.get("loc", ()))
        case_label = ""
        if location and location[0] == "cases" and len(location) > 1:
            index = location[1]
            case_id = None
            if isinstance(raw, dict):
                cases = raw.get("cases")
                if isinstance(cases, list) and isinstance(index, int) and index < len(cases):
                    entry = cases[index]
                    if isinstance(entry, dict):
                        case_id = entry.get("case_id")
            case_label = f"case[{index}]" + (f" '{case_id}'" if case_id else "")
            location = location[2:]
        field_path = ".".join(str(part) for part in location) or "(manifest)"
        prefix = f"{case_label}: " if case_label else ""
        lines.append(f"  - {prefix}{field_path}: {error.get('msg')}")
    return "\n".join(lines)


def _read_document(path: Path) -> tuple[Any, str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"cannot read suite manifest {path}: {exc}") from exc
    try:
        if path.suffix.lower() == ".json":
            data = json.loads(text)
        else:
            data = yaml.safe_load(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path}: invalid JSON ({exc.msg} at line {exc.lineno})") from exc
    except yaml.YAMLError as exc:
        raise ManifestError(f"{path}: invalid YAML ({exc})") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{path}: manifest must contain a mapping at the top level")
    return data, text


def _resolve_ref(
    ref: Any, base_dir: Path, case_id: str, field_name: str
) -> tuple[str | None, str | None]:
    """Return (text, error) for a saved output reference."""
    if ref is None:
        return None, None
    if ref.error and ref.text is None and ref.path is None:
        return None, ref.error
    if ref.text is not None:
        return ref.text, ref.error
    if ref.path:
        candidate = _safe_suite_path(ref.path, base_dir, f"case '{case_id}': {field_name} path")
        if not candidate.is_file():
            raise ManifestError(
                f"case '{case_id}': {field_name} path does not exist: {ref.path}"
            )
        try:
            return candidate.read_text(encoding="utf-8"), ref.error
        except OSError as exc:
            raise ManifestError(
                f"case '{case_id}': cannot read {field_name} file {ref.path}: {exc}"
            ) from exc
    return None, ref.error


def _compile_validator(validator: Any, base_dir: Path, case_id: str, index: int) -> None:
    label = f"case '{case_id}': validators[{index}]"
    if isinstance(validator, RegexValidator):
        try:
            re.compile(validator.pattern)
        except re.error as exc:
            raise ManifestError(f"{label}: invalid regex pattern: {exc}") from exc
    if isinstance(validator, JsonSchemaValidator):
        if validator.schema_path and validator.definition:
            raise ManifestError(f"{label}: declare either 'schema_path' or 'schema', not both")
        if validator.schema_path:
            schema_file = _safe_suite_path(validator.schema_path, base_dir, f"{label}: schema_path")
            if not schema_file.is_file():
                raise ManifestError(
                    f"{label}: schema_path does not exist: {validator.schema_path}"
                )
            try:
                schema = json.loads(schema_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ManifestError(f"{label}: cannot read JSON Schema: {exc}") from exc
            validator.definition = schema
        try:
            validator_for(validator.definition).check_schema(validator.definition)
        except Exception as exc:  # jsonschema raises SchemaError with details
            raise ManifestError(f"{label}: invalid JSON Schema: {exc}") from exc


def _resolved_hash(manifest: SuiteManifest, cases: list[ResolvedCase]) -> str:
    payload = {
        "manifest": manifest.model_dump(mode="json"),
        "cases": [
            {
                "case_id": resolved.case_id,
                "baseline": resolved.baseline_text,
                "baseline_error": resolved.baseline_error,
                "candidate": resolved.candidate_text,
                "candidate_error": resolved.candidate_error,
            }
            for resolved in cases
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def load_suite(path: Path | str) -> Suite:
    """Load, validate and resolve a migration suite manifest."""
    suite_path = Path(path).expanduser()
    if not suite_path.is_file():
        raise ManifestError(f"suite manifest not found: {suite_path}")
    raw, _text = _read_document(suite_path)
    try:
        manifest = SuiteManifest.model_validate(raw)
    except ValidationError as exc:
        raise ManifestError(
            f"invalid suite manifest {suite_path}:\n{_format_validation_error(exc, raw)}"
        ) from exc

    if not manifest.cases:
        raise ManifestError(f"suite manifest {suite_path} contains no cases")

    duplicates = {case_id for case_id in manifest.case_ids if manifest.case_ids.count(case_id) > 1}
    if duplicates:
        raise ManifestError(
            "duplicate case_id values: " + ", ".join(sorted(duplicates))
        )

    base_dir = suite_path.parent
    resolved_cases: list[ResolvedCase] = []
    for case in manifest.cases:
        for index, validator in enumerate(case.validators):
            _compile_validator(validator, base_dir, case.case_id, index)
        baseline_ref = case.baseline or case.expected_output
        baseline_text, baseline_error = _resolve_ref(
            baseline_ref, base_dir, case.case_id, "baseline"
        )
        candidate_text, candidate_error = _resolve_ref(
            case.candidate_output, base_dir, case.case_id, "candidate_output"
        )
        resolved_cases.append(
            ResolvedCase(
                case=case,
                baseline_text=baseline_text,
                baseline_error=baseline_error,
                candidate_text=candidate_text,
                candidate_error=candidate_error,
            )
        )

    return Suite(
        manifest=manifest,
        path=suite_path,
        base_dir=base_dir,
        sha256=_resolved_hash(manifest, resolved_cases),
        cases=resolved_cases,
    )


__all__ = ["ResolvedCase", "Suite", "SuiteManifest", "load_suite"]
