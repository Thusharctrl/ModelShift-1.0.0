"""HTML/JSON report generation from stored scan and run payloads (FR-09).

The renderer is offline-only: it reads what is in the state store and never calls a
provider or a lifecycle source. Output is a single self-contained HTML file plus a
machine-readable JSON summary.
"""

from __future__ import annotations

import json
import uuid
from importlib import resources
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from jinja2 import Environment, select_autoescape

from . import DISCLAIMER, __version__
from .models import EvaluationRun, ScanResult, iso, utcnow
from .redact import redact_obj
from .settings import Settings, settings_hash

TEMPLATE_RESOURCE = "data/report.html.j2"

LIMITATIONS: tuple[str, ...] = (
    "Detection is limited to the supported patterns in docs/SUPPORTED_PATTERNS.md. "
    "Model IDs built at runtime, loaded from a database, or written in other languages "
    "are not covered.",
    "Lifecycle facts come only from the registry entries shipped with or added to the "
    "tool. A model that has no record is reported as unknown, which is not evidence "
    "that the model is still active.",
    "A passing migration case means the configured deterministic checks passed for that "
    "case. It does not establish semantic equivalence, latency parity, cost parity or "
    "production safety.",
    "Cases without a saved baseline or a validator are marked not comparable rather "
    "than passed.",
    "Provider-side model aliases, sampling and backend routing can change outputs "
    "between runs, so exact replay is not guaranteed even with identical parameters.",
)


def _truncate(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    return value if len(value) <= limit else value[: limit - 3] + "..."


def _portable_location(path: Any, label: Any = None) -> str:
    if (
        isinstance(label, str)
        and label not in {"", ".", ".."}
        and "/" not in label
        and "\\" not in label
    ):
        if not PurePosixPath(label).is_absolute() and not PureWindowsPath(label).drive:
            return label
    if isinstance(path, str) and path:
        name = PurePosixPath(path.replace("\\", "/")).name
        if name:
            return name
    return "unknown"


def portable_report_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a report-shaped copy with machine-specific metadata paths removed."""
    portable = json.loads(json.dumps(payload))
    repository = portable.get("repository")
    if isinstance(repository, dict):
        location = _portable_location(repository.get("path"), repository.get("label"))
        repository["path"] = location
        repository["label"] = location

    scan = portable.get("scan")
    if isinstance(scan, dict) and scan.get("repo_path") is not None:
        label = repository.get("label") if isinstance(repository, dict) else None
        scan["repo_path"] = _portable_location(scan.get("repo_path"), label)

    suite = portable.get("suite")
    if not isinstance(suite, dict):
        migration = portable.get("migration")
        suite = migration.get("suite") if isinstance(migration, dict) else None
    if isinstance(suite, dict) and suite.get("path") is not None:
        suite["path"] = _portable_location(suite.get("path"))
    return portable


def scan_payload(
    scan: ScanResult, settings: Settings, *, registry_id: str | None = None
) -> dict[str, Any]:
    """Serialisable record stored by ``scan`` / ``lifecycle check``."""
    return {
        "scan_id": scan.scan_id,
        "created_at": iso(scan.finished_at),
        "tool_version": __version__,
        "registry_id": registry_id,
        "repository": {
            "path": scan.repo_path,
            "label": Path(scan.repo_path).name or scan.repo_path,
        },
        "scan": scan.model_dump(mode="json"),
        "config_hash": settings_hash(settings),
    }


def run_payload(run: EvaluationRun, suite: Any, settings: Settings) -> dict[str, Any]:
    """Serialisable record stored by ``test``."""
    return {
        "run_id": run.run_id,
        "created_at": iso(run.finished_at or utcnow()),
        "tool_version": __version__,
        "repository": {
            "path": str(suite.path.parent),
            "label": suite.path.parent.name or str(suite.path.parent),
        },
        "run": run.model_dump(mode="json"),
        "suite": {
            "suite_id": suite.suite_id,
            "suite_hash": suite.sha256,
            "path": str(suite.path),
            "case_count": len(suite.cases),
            "description": suite.manifest.description,
        },
        "config_hash": settings_hash(settings),
    }


def _prepare_scan(
    scan_body: dict[str, Any] | None, settings: Settings
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, int]]:
    if not scan_body or not scan_body.get("scan"):
        return None, [], {"critical": 0, "warning": 0, "info": 0}
    scan = json.loads(json.dumps(scan_body["scan"]))
    if not settings.report.include_snippets:
        for finding in scan.get("findings", []):
            finding["snippet"] = None
    severities = {"critical": 0, "warning": 0, "info": 0}
    for alert in scan.get("alerts", []):
        severity = alert.get("severity", "info")
        severities[severity] = severities.get(severity, 0) + 1
    unresolved = [
        finding
        for finding in scan.get("findings", [])
        if finding.get("review_state") == "unresolved"
        or (finding.get("review_state") == "review_candidate" and not finding.get("model_id"))
    ]
    return scan, unresolved, severities


def _prepare_run(run_body: dict[str, Any] | None, settings: Settings) -> dict[str, Any] | None:
    if not run_body or not run_body.get("run"):
        return None
    run = json.loads(json.dumps(run_body["run"]))
    max_chars = settings.report.max_output_chars
    for case in run.get("cases", []):
        case["candidate_output"] = _truncate(case.get("candidate_output"), max_chars)
        case["baseline_output"] = _truncate(case.get("baseline_output"), max_chars)
        if case.get("diff"):
            case["diff"]["diff"] = _truncate(case["diff"].get("diff"), max_chars)
        if not settings.report.include_outputs:
            case["candidate_output"] = None
            case["baseline_output"] = None
            if case.get("diff"):
                case["diff"]["diff"] = None
    suite = json.loads(json.dumps(run_body.get("suite", {})))
    return {"run": run, "suite": suite}


def build_report_payload(
    *,
    scan_body: dict[str, Any] | None,
    run_body: dict[str, Any] | None,
    settings: Settings,
) -> dict[str, Any]:
    """Merge an optional scan record and an optional run record into a report payload."""
    scan, unresolved, severities = _prepare_scan(scan_body, settings)
    migration = _prepare_run(run_body, settings)
    repository_data = (
        (scan_body or {}).get("repository")
        or (run_body or {}).get("repository")
        or {"path": "", "label": "unknown"}
    )
    repository = dict(repository_data)
    scan_summary = None
    if scan:
        stats = scan.get("stats", {})
        scan_summary = {
            "scan_id": scan.get("scan_id"),
            "scanned_at": scan.get("finished_at"),
            "files_scanned": stats.get("files_scanned", 0),
            "files_skipped": stats.get("files_skipped", 0),
            "findings": stats.get("findings", 0),
            "confirmed": stats.get("confirmed", 0),
            "review_candidates": stats.get("review_candidates", 0),
            "unresolved": stats.get("unresolved", 0),
            "duration_ms": stats.get("duration_ms", 0),
            "alerts": severities,
        }
    cases_summary = None
    if migration:
        summary = migration["run"].get("summary", {})
        cases_summary = {
            "total": summary.get("total", 0),
            "passed": summary.get("passed", 0),
            "failed": summary.get("failed", 0),
            "errors": summary.get("errors", 0),
            "not_comparable": summary.get("not_comparable", 0),
            "regression_rate": summary.get("regression_rate", 0.0),
            "candidate": migration["run"].get("candidate_id"),
            "mode": migration["run"].get("mode"),
        }
    notices: list[str] = list((scan or {}).get("notices", []))
    payload: dict[str, Any] = {
        "schema_version": 1,
        "tool_version": __version__,
        "generated_at": iso(utcnow()),
        "repository": repository,
        "registry_id": (scan_body or {}).get("registry_id"),
        "config_hash": (scan_body or {}).get("config_hash") or (run_body or {}).get("config_hash"),
        "scan": scan,
        "scan_summary": scan_summary,
        "migration": migration,
        "cases_summary": cases_summary,
        "unresolved": unresolved,
        "notices": notices,
        "limitations": list(LIMITATIONS),
        "disclaimer": DISCLAIMER,
    }
    payload = portable_report_payload(payload)
    if settings.report.redact:
        payload = redact_obj(payload)
    return payload


def render_html(payload: dict[str, Any]) -> str:
    template_text = (
        resources.files("modelshift").joinpath(TEMPLATE_RESOURCE).read_text(encoding="utf-8")
    )
    environment = Environment(
        autoescape=select_autoescape(default=True, default_for_string=True),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = environment.from_string(template_text)
    return template.render(**payload)


def render_json(payload: dict[str, Any], *, for_stdout: bool = False) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=for_stdout, sort_keys=False) + "\n"


def write_report(
    payload: dict[str, Any],
    *,
    html_path: Path | None,
    json_path: Path | None,
    force: bool = False,
) -> dict[str, Any]:
    """Write the requested artifacts and return the artifact record."""
    existing = [str(path) for path in (html_path, json_path) if path is not None and path.exists()]
    if existing and not force:
        raise FileExistsError("refusing to overwrite report artifact(s): " + ", ".join(existing))
    written_html: str | None = None
    written_json: str | None = None
    if html_path is not None:
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(render_html(payload), encoding="utf-8")
        written_html = str(html_path)
    if json_path is not None:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(render_json(payload), encoding="utf-8")
        written_json = str(json_path)
    return {
        "artifact_id": uuid.uuid4().hex[:12],
        "created_at": iso(utcnow()),
        "html_path": written_html,
        "json_path": written_json,
        "scan_id": (payload.get("scan") or {}).get("scan_id"),
        "run_id": (payload.get("migration") or {}).get("run", {}).get("run_id"),
        "config_hash": payload.get("config_hash"),
        "tool_version": payload.get("tool_version"),
    }


__all__ = [
    "LIMITATIONS",
    "build_report_payload",
    "portable_report_payload",
    "render_html",
    "render_json",
    "run_payload",
    "scan_payload",
    "write_report",
]
