"""Core data entities (PRD 4.2) shared by the scanner, lifecycle service, runner and report."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class Provider(str, Enum):
    openai = "openai"
    anthropic = "anthropic"
    google = "google"
    azure_openai = "azure_openai"
    unknown = "unknown"


class LifecycleStatus(str, Enum):
    active = "active"
    deprecated = "deprecated"
    scheduled_for_retirement = "scheduled_for_retirement"
    retired = "retired"
    unknown = "unknown"


class SourceStatus(str, Enum):
    ok = "ok"
    stale = "stale"
    fetch_failed = "fetch_failed"
    unverified = "unverified"


class Confidence(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class ReviewState(str, Enum):
    confirmed = "confirmed"
    review_candidate = "review_candidate"
    unresolved = "unresolved"


class Severity(str, Enum):
    critical = "critical"
    warning = "warning"
    info = "info"


DetectionType = Literal[
    "sdk_call",
    "positional_model_arg",
    "model_constant",
    "config_key",
    "env_example",
    "string_literal",
]
Method = Literal["ast", "tokenize", "config_parser", "env_parser"]


class DependencyFinding(BaseModel):
    """One supported model reference found in the scanned repository."""

    path: str = Field(description="Repository-relative path with forward slashes.")
    line: int | None = None
    column: int | None = None
    provider: Provider = Provider.unknown
    model_id: str | None = None
    value: str | None = Field(default=None, description="Raw matched value or expression.")
    key: str | None = Field(default=None, description="Argument/key name that carried the value.")
    detection_type: DetectionType
    method: Method
    confidence: Confidence
    review_state: ReviewState
    snippet: str | None = None

    @property
    def location(self) -> str:
        return f"{self.path}:{self.line}" if self.line else self.path


class LifecycleRecord(BaseModel):
    """Curated lifecycle fact with its official evidence pointer."""

    model_config = ConfigDict(extra="forbid")

    model_id: str
    provider: Provider
    status: LifecycleStatus
    announced_at: str | None = None
    shutdown_at: str | None = None
    replacement_id: str | None = None
    source_url: str
    source_id: str | None = None
    excerpt: str | None = None
    verified_at: str | None = None
    source_status: SourceStatus = SourceStatus.ok
    last_attempt_at: str | None = None
    notes: str | None = None
    conflict: bool = False
    conflict_note: str | None = None

    @model_validator(mode="after")
    def _retired_needs_shutdown_or_note(self) -> "LifecycleRecord":
        # A retirement without any date is allowed but must stay visibly unknown.
        if self.status is LifecycleStatus.retired and not self.shutdown_at:
            self.announced_at = self.announced_at or None
        return self


class LifecycleSource(BaseModel):
    """An approved official lifecycle document."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    url: str
    title: str
    publisher: Provider
    parser: Literal["structured_json", "html_keyword"] = "html_keyword"
    snapshot_path: str | None = Field(
        default=None, description="Saved official snapshot, relative to the sources file."
    )
    retrieved_at: str | None = None


class LifecycleAlert(BaseModel):
    """Lifecycle state of one detected model, with evidence and freshness."""

    model_id: str
    provider: Provider
    status: LifecycleStatus
    severity: Severity
    message: str
    announced_at: str | None = None
    shutdown_at: str | None = None
    release_at: str | None = None
    days_until_shutdown: int | None = None
    replacement_id: str | None = None
    source_url: str | None = None
    source_id: str | None = None
    excerpt: str | None = None
    verified_at: str | None = None
    source_status: SourceStatus = SourceStatus.unverified
    conflict: bool = False
    conflict_note: str | None = None
    match_kind: Literal["exact", "alias", "none"] = "exact"
    findings: list[DependencyFinding] = Field(default_factory=list)
    review_candidates: list[str] = Field(
        default_factory=list, description="Similar registry IDs shown for review only."
    )


class CaseMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class OutputRef(BaseModel):
    """A saved text artifact: an inline string or a path relative to the manifest."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    path: str | None = None
    text: str | None = None
    error: str | None = None

    def is_empty(self) -> bool:
        return self.text is None and self.path is None and self.error is None


class BaseValidator(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str | None = None


class ExactValidator(BaseValidator):
    type: Literal["exact"] = "exact"
    expected: str
    case_sensitive: bool = True
    normalize_whitespace: bool = False


class ContainsValidator(BaseValidator):
    type: Literal["contains"] = "contains"
    value: str
    case_sensitive: bool = True


class RegexValidator(BaseValidator):
    type: Literal["regex"] = "regex"
    pattern: str
    flags: list[Literal["IGNORECASE", "MULTILINE", "DOTALL"]] = Field(default_factory=list)


class RequiredFieldsValidator(BaseValidator):
    type: Literal["required_fields"] = "required_fields"
    fields: list[str]
    allow_empty_string: bool = False


class JsonValidValidator(BaseValidator):
    type: Literal["json_valid"] = "json_valid"
    allow_code_fence: bool = True


class JsonSchemaValidator(BaseValidator):
    type: Literal["json_schema"] = "json_schema"
    schema_path: str | None = None
    definition: dict[str, Any] | None = Field(default=None, alias="schema")
    allow_code_fence: bool = True

    @model_validator(mode="after")
    def _needs_schema(self) -> "JsonSchemaValidator":
        if not self.schema_path and not self.definition:
            raise ValueError("json_schema validator needs 'schema_path' or 'schema'")
        return self


Validator = Annotated[
    ExactValidator
    | ContainsValidator
    | RegexValidator
    | RequiredFieldsValidator
    | JsonValidValidator
    | JsonSchemaValidator,
    Field(discriminator="type"),
]


class TestCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    description: str | None = None
    input: str | None = None
    messages: list[CaseMessage] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    baseline: OutputRef | None = None
    expected_output: OutputRef | None = Field(
        default=None, description="Shortcut for a baseline supplied as expected value."
    )
    candidate_output: OutputRef | None = Field(
        default=None, description="Saved candidate response used by offline replay."
    )
    validators: list[Validator] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _needs_input(self) -> "TestCase":
        if not self.messages and not self.input:
            raise ValueError("case needs 'input' or 'messages'")
        if self.input and self.messages:
            raise ValueError("case must declare either 'input' or 'messages', not both")
        if not self.validators and not self.baseline and not self.expected_output:
            raise ValueError(
                "case needs at least one validator, a baseline or an expected_output"
            )
        return self


class ValidatorResult(BaseModel):
    validator: str
    type: str
    status: Literal["passed", "failed", "error", "skipped"]
    message: str
    expected: str | None = None
    actual: str | None = None


class BaselineDiff(BaseModel):
    kind: Literal["json", "text", "none"] = "none"
    changed_lines: int = 0
    summary: str = ""
    diff: str | None = None


class CaseResult(BaseModel):
    case_id: str
    status: Literal["passed", "failed", "not_comparable", "error"]
    validators: list[ValidatorResult] = Field(default_factory=list)
    failure_class: str | None = None
    baseline_available: bool = False
    candidate_output: str | None = None
    baseline_output: str | None = None
    diff: BaselineDiff | None = None
    latency_ms: float | None = None
    error_code: str | None = None
    message: str | None = None


class EvaluationRun(BaseModel):
    run_id: str
    suite_id: str
    suite_hash: str
    mode: Literal["offline", "live"]
    incumbent_id: str | None = None
    candidate_id: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    finished_at: datetime | None = None
    request_count: int = 0
    cost_estimate_usd: float | None = None
    status: Literal["passed", "failed", "inconclusive", "error"] = "inconclusive"
    cases: list[CaseResult] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class ScanStats(BaseModel):
    files_scanned: int = 0
    files_skipped: int = 0
    findings: int = 0
    confirmed: int = 0
    review_candidates: int = 0
    unresolved: int = 0
    duration_ms: float = 0.0
    by_provider: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)


class ScanResult(BaseModel):
    scan_id: str
    repo_path: str
    started_at: datetime
    finished_at: datetime
    tool_version: str
    config_hash: str
    findings: list[DependencyFinding] = Field(default_factory=list)
    alerts: list[LifecycleAlert] = Field(default_factory=list)
    stats: ScanStats = Field(default_factory=ScanStats)
    skipped: list[str] = Field(default_factory=list)
    skipped_examples: list[str] = Field(default_factory=list)
    skipped_reasons: dict[str, int] = Field(default_factory=dict)
    unsupported_files: list[str] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
