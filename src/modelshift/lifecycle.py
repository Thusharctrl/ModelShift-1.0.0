"""Lifecycle registry, exact/alias matching and evidence-backed alerts.

Matching policy (``docs/DECISIONS.md`` #5): exact model IDs plus explicitly curated
aliases. Near matches are surfaced for review and never produce a definitive alert.
An unknown status is never converted into ``active``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from importlib import resources
from pathlib import Path
from typing import Any, Iterable, Literal

from pydantic import ValidationError

from . import __version__
from .errors import RegistryError
from .models import (
    DependencyFinding,
    LifecycleAlert,
    LifecycleRecord,
    LifecycleSource,
    LifecycleStatus,
    Provider,
    ReviewState,
    Severity,
    SourceStatus,
)
from .patterns import normalize_model_id
from .redact import redact
from .settings import LifecycleSettings

DEFAULT_REGISTRY_RESOURCE = "data/registry.json"
REGISTRY_FILENAME = "registry.json"


def bundled_registry_path() -> Path:
    return Path(str(resources.files("modelshift").joinpath(DEFAULT_REGISTRY_RESOURCE)))


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        parsed_date = parse_date(text)
        return (
            datetime(parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=timezone.utc)
            if parsed_date
            else None
        )
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


@dataclass
class Registry:
    """Versioned local lifecycle registry with captured official evidence."""

    registry_id: str
    records: dict[str, LifecycleRecord]
    aliases: dict[str, str]
    sources: list[LifecycleSource] = field(default_factory=list)
    freshness_days: int = 90
    updated_at: str | None = None
    notes: list[str] = field(default_factory=list)
    path: Path | None = None

    # -- construction ------------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, Any], *, path: Path | None = None) -> "Registry":
        record_entries = data.get("records")
        if not isinstance(record_entries, list) or not record_entries:
            raise RegistryError("registry must contain a non-empty 'records' list")
        records: dict[str, LifecycleRecord] = {}
        for index, entry in enumerate(record_entries):
            try:
                record = LifecycleRecord.model_validate(entry)
            except ValidationError as exc:
                model_hint = entry.get("model_id") if isinstance(entry, dict) else None
                raise RegistryError(
                    f"invalid lifecycle record #{index + 1}"
                    + (f" ({model_hint})" if model_hint else "")
                    + f": {exc}"
                ) from exc
            key = normalize_model_id(record.model_id)
            if key in records:
                raise RegistryError(f"duplicate lifecycle record for model id: {record.model_id}")
            records[key] = record

        aliases: dict[str, str] = {}
        for alias, target in (data.get("aliases") or {}).items():
            if not isinstance(alias, str) or not isinstance(target, str):
                raise RegistryError("registry aliases must map strings to strings")
            target_key = normalize_model_id(target)
            if target_key not in records:
                raise RegistryError(
                    f"alias '{alias}' points at '{target}', which has no lifecycle record"
                )
            aliases[normalize_model_id(alias)] = target_key

        try:
            sources = [LifecycleSource.model_validate(item) for item in data.get("sources", [])]
        except ValidationError as exc:
            raise RegistryError(f"invalid lifecycle source entry: {exc}") from exc

        return cls(
            registry_id=str(data.get("registry_id") or "modelshift-registry"),
            records=records,
            aliases=aliases,
            sources=sources,
            freshness_days=int(data.get("freshness_days") or 90),
            updated_at=data.get("updated_at"),
            notes=list(data.get("notes") or []),
            path=path,
        )

    @classmethod
    def load(cls, path: Path | str | None = None) -> "Registry":
        registry_path = Path(path) if path is not None else bundled_registry_path()
        if not registry_path.is_file():
            raise RegistryError(f"lifecycle registry not found: {registry_path}")
        try:
            raw = json.loads(registry_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RegistryError(f"cannot read lifecycle registry {registry_path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise RegistryError(f"lifecycle registry {registry_path} must be a JSON object")
        registry = cls.from_dict(raw, path=registry_path)
        registry.notes.extend(
            [
                "Records are a curated snapshot of official provider lifecycle notices; "
                "review them against the source URL before operational use.",
                f"ModelShift {__version__}",
            ]
        )
        return registry

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "registry_id": self.registry_id,
            "tool_version": __version__,
            "updated_at": self.updated_at,
            "freshness_days": self.freshness_days,
            "notes": self.notes,
            "records": [record.model_dump(mode="json") for record in self.records.values()],
            "aliases": dict(self.aliases),
            "sources": [source.model_dump(mode="json") for source in self.sources],
        }

    def save(self, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return target

    # -- lookup ------------------------------------------------------------------
    def lookup(self, model_id: str) -> tuple[LifecycleRecord | None, Literal["exact", "alias", "none"]]:
        key = normalize_model_id(model_id)
        if key in self.records:
            return self.records[key], "exact"
        alias_target = self.aliases.get(key)
        if alias_target is not None and alias_target in self.records:
            return self.records[alias_target], "alias"
        return None, "none"

    def near_matches(self, model_id: str, ratio: float = 0.9, limit: int = 3) -> list[str]:
        """Similar registry IDs for human review only — never used to raise an alert."""
        key = normalize_model_id(model_id)
        scored: list[tuple[float, str]] = []
        for candidate_key, record in self.records.items():
            if candidate_key == key:
                continue
            score = SequenceMatcher(None, key, candidate_key).ratio()
            if score >= ratio:
                scored.append((score, record.model_id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [model_id for _, model_id in scored[:limit]]

    def records_for_source(self, source_id: str) -> list[LifecycleRecord]:
        return [record for record in self.records.values() if record.source_id == source_id]


def _is_fresh(record: LifecycleRecord, freshness_days: int, now: datetime) -> bool:
    verified = parse_datetime(record.verified_at)
    if verified is None:
        return False
    return now - verified <= timedelta(days=freshness_days)


def _severity_for(
    status: LifecycleStatus,
    source_status: SourceStatus,
    days_until_shutdown: int | None,
    settings: LifecycleSettings,
    *,
    conflict: bool = False,
) -> Severity:
    if status is LifecycleStatus.retired:
        severity = Severity.critical
    elif status is LifecycleStatus.scheduled_for_retirement:
        within_window = (
            days_until_shutdown is not None and days_until_shutdown <= settings.critical_window_days
        )
        severity = Severity.critical if within_window else Severity.warning
    elif status is LifecycleStatus.deprecated:
        severity = Severity.warning
    elif status is LifecycleStatus.unknown:
        severity = Severity.warning
    else:
        severity = Severity.info
    if source_status in (SourceStatus.stale, SourceStatus.fetch_failed, SourceStatus.unverified):
        if severity is Severity.info:
            severity = Severity.warning
    if conflict and severity is Severity.info:
        severity = Severity.warning
    if status.value in settings.critical_statuses and severity is not Severity.critical:
        severity = Severity.critical
    return severity


def _message(
    record: LifecycleRecord | None,
    model_id: str,
    source_status: SourceStatus,
    days_until_shutdown: int | None,
    conflict: bool = False,
) -> str:
    if record is None:
        return (
            f"{model_id} has no lifecycle record in the active registry; "
            "unknown status is not evidence that the model is active"
        )
    status = record.status
    if status is LifecycleStatus.retired:
        text = f"{model_id} is retired"
        if record.shutdown_at:
            text += f" (shutdown {record.shutdown_at})"
        else:
            text += " (shutdown date not recorded)"
    elif status is LifecycleStatus.scheduled_for_retirement:
        text = f"{model_id} is scheduled for retirement"
        if record.shutdown_at:
            text += f" on {record.shutdown_at}"
        if days_until_shutdown is not None:
            text += f" ({days_until_shutdown} days remaining)"
    elif status is LifecycleStatus.deprecated:
        text = f"{model_id} is deprecated"
        if record.shutdown_at:
            text += f" with retirement announced for {record.shutdown_at}"
    elif status is LifecycleStatus.active:
        text = f"{model_id} is active according to the recorded source"
    else:
        text = f"{model_id} has unknown lifecycle status in the registry"
    if record.replacement_id:
        text += f"; official replacement: {record.replacement_id}"
    if source_status is SourceStatus.stale:
        text += f"; evidence is stale (last verified {record.verified_at})"
    elif source_status is SourceStatus.fetch_failed:
        text += "; last source refresh failed, previous facts retained"
    elif source_status is SourceStatus.unverified:
        text += "; no verified official source for this record"
    if conflict:
        text += "; approved sources disagree, review required"
    return text


def evaluate_findings(
    findings: Iterable[DependencyFinding],
    registry: Registry,
    settings: LifecycleSettings,
    *,
    now: datetime | None = None,
) -> list[LifecycleAlert]:
    """Match detected model IDs to the registry and produce one alert per model."""
    moment = now or datetime.now(timezone.utc)
    grouped: dict[str, list[DependencyFinding]] = {}
    display: dict[str, str] = {}
    for finding in findings:
        if not finding.model_id:
            continue
        key = normalize_model_id(finding.model_id)
        grouped.setdefault(key, []).append(finding)
        display.setdefault(key, finding.model_id)

    alerts: list[LifecycleAlert] = []
    for key, group in grouped.items():
        model_id = display[key]
        record, match_kind = registry.lookup(model_id)
        review_candidates = registry.near_matches(model_id, settings.near_match_ratio)
        if record is None:
            provider = group[0].provider
            alerts.append(
                LifecycleAlert(
                    model_id=model_id,
                    provider=provider,
                    status=LifecycleStatus.unknown,
                    severity=Severity.warning,
                    message=_message(None, model_id, SourceStatus.unverified, None),
                    source_status=SourceStatus.unverified,
                    match_kind="none",
                    findings=group,
                    review_candidates=review_candidates,
                )
            )
            continue

        source_status = record.source_status
        if record.source_status is SourceStatus.ok and not _is_fresh(
            record, settings.freshness_days, moment
        ):
            source_status = SourceStatus.stale
        shutdown_date = parse_date(record.shutdown_at)
        days_until = (
            (shutdown_date - moment.date()).days if shutdown_date is not None else None
        )
        severity = _severity_for(
            record.status,
            source_status,
            days_until,
            settings,
            conflict=record.conflict,
        )
        alerts.append(
            LifecycleAlert(
                model_id=model_id,
                provider=record.provider,
                status=record.status,
                severity=severity,
                message=_message(
                    record, model_id, source_status, days_until, conflict=record.conflict
                ),
                announced_at=record.announced_at,
                shutdown_at=record.shutdown_at,
                release_at=None,
                days_until_shutdown=days_until,
                replacement_id=record.replacement_id,
                source_url=record.source_url,
                source_id=record.source_id,
                excerpt=redact(record.excerpt),
                verified_at=record.verified_at,
                source_status=source_status,
                conflict=record.conflict,
                conflict_note=record.conflict_note,
                match_kind=match_kind,
                findings=group,
                review_candidates=review_candidates,
            )
        )

    order = {Severity.critical: 0, Severity.warning: 1, Severity.info: 2}
    alerts.sort(key=lambda alert: (order[alert.severity], alert.model_id))
    return alerts


def critical_alerts(alerts: Iterable[LifecycleAlert]) -> list[LifecycleAlert]:
    return [alert for alert in alerts if alert.severity is Severity.critical]


def unresolved_findings(findings: Iterable[DependencyFinding]) -> list[DependencyFinding]:
    return [
        finding
        for finding in findings
        if finding.review_state is ReviewState.unresolved or (
            finding.review_state is ReviewState.review_candidate and not finding.model_id
        )
    ]


__all__ = [
    "Registry",
    "bundled_registry_path",
    "critical_alerts",
    "evaluate_findings",
    "parse_date",
    "parse_datetime",
    "unresolved_findings",
    "REGISTRY_FILENAME",
]
