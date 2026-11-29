"""Registry loading, exact/alias matching, freshness and alert severity."""

from __future__ import annotations

import pytest

from conftest import make_finding
from modelshift.errors import RegistryError
from modelshift.lifecycle import (
    Registry,
    critical_alerts,
    evaluate_findings,
    parse_date,
)
from modelshift.models import LifecycleStatus, Severity, SourceStatus
from modelshift.settings import LifecycleSettings


def _alerts(model_id: str, registry: Registry, now, **settings_kwargs):
    return evaluate_findings(
        [make_finding(model_id)],
        registry,
        LifecycleSettings(**settings_kwargs),
        now=now,
    )


def test_exact_match_retired_is_critical(test_registry, fixed_now):
    alerts = _alerts("acme-legacy-1000", test_registry, fixed_now)
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.status is LifecycleStatus.retired
    assert alert.severity is Severity.critical
    assert alert.match_kind == "exact"
    assert alert.replacement_id == "acme-modern-2"
    assert alert.source_url == "https://example.com/acme/deprecations"
    assert alert.verified_at == "2026-09-01T00:00:00Z"
    assert "2026-01-15" in alert.message


def test_alias_match_records_the_alias_kind(test_registry, fixed_now):
    alerts = _alerts("acme-legacy-alias", test_registry, fixed_now)
    assert alerts[0].match_kind == "alias"
    assert alerts[0].model_id == "acme-legacy-alias"
    assert alerts[0].status is LifecycleStatus.retired


def test_unknown_model_is_warning_not_active(test_registry, fixed_now):
    alerts = _alerts("acme-never-registered", test_registry, fixed_now)
    alert = alerts[0]
    assert alert.status is LifecycleStatus.unknown
    assert alert.severity is Severity.warning
    assert alert.source_status is SourceStatus.unverified
    assert alert.source_url is None
    assert "not evidence" in alert.message


def test_scheduled_retirement_inside_window_is_critical(test_registry, fixed_now):
    alert = _alerts("acme-scheduled-500", test_registry, fixed_now)[0]
    assert alert.status is LifecycleStatus.scheduled_for_retirement
    assert alert.days_until_shutdown == 10
    assert alert.severity is Severity.critical


def test_scheduled_retirement_outside_window_is_warning(test_registry, fixed_now):
    alert = _alerts(
        "acme-scheduled-500", test_registry, fixed_now, critical_window_days=3
    )[0]
    assert alert.severity is Severity.warning


def test_stale_evidence_is_visible(test_registry, fixed_now):
    alert = _alerts("acme-stale-7", test_registry, fixed_now)[0]
    assert alert.status is LifecycleStatus.active
    assert alert.source_status is SourceStatus.stale
    assert alert.severity is Severity.warning
    assert "stale" in alert.message


def test_unknown_status_record_stays_unknown(test_registry, fixed_now):
    alert = _alerts("acme-unknown-9", test_registry, fixed_now)[0]
    assert alert.status is LifecycleStatus.unknown
    assert alert.severity is Severity.warning


def test_near_matches_are_review_only(test_registry, fixed_now):
    alert = _alerts("acme-legacy-1001", test_registry, fixed_now)[0]
    assert alert.match_kind == "none"
    assert alert.status is LifecycleStatus.unknown
    assert alert.source_url is None
    assert "acme-legacy-1000" in alert.review_candidates


def test_alerts_group_repeated_findings_and_sort_by_severity(test_registry, fixed_now):
    findings = [
        make_finding("acme-legacy-1000"),
        make_finding("acme-legacy-1000", path="app/other.py", line=3),
        make_finding("acme-active-1"),
    ]
    alerts = evaluate_findings(findings, test_registry, LifecycleSettings(), now=fixed_now)
    assert [alert.severity for alert in alerts] == [Severity.critical, Severity.info]
    assert len(alerts[0].findings) == 2
    assert critical_alerts(alerts) == [alerts[0]]


def test_bundled_registry_is_loadable_and_cited():
    registry = Registry.load()
    assert registry.records
    assert registry.sources
    for record in registry.records.values():
        assert record.source_url.startswith("https://")
        if record.source_status is SourceStatus.ok:
            assert record.verified_at and record.excerpt
        else:
            assert record.status is LifecycleStatus.unknown or record.notes


def test_parse_date_variants():
    assert parse_date("2026-01-15") is not None
    assert parse_date("2026-01-15T00:00:00Z") is not None
    assert parse_date(None) is None
    assert parse_date("not-a-date") is None


def _record(**overrides) -> dict:
    data = {
        "model_id": "acme-x-1",
        "provider": "openai",
        "status": "active",
        "source_url": "https://example.com/acme",
        "verified_at": "2026-09-01T00:00:00Z",
    }
    data.update(overrides)
    return data


def test_registry_rejects_duplicate_records():
    with pytest.raises(RegistryError, match="duplicate"):
        Registry.from_dict({"records": [_record(), _record()]})


def test_registry_rejects_alias_without_target():
    with pytest.raises(RegistryError, match="alias"):
        Registry.from_dict({"records": [_record()], "aliases": {"old": "missing-model"}})


def test_registry_requires_records():
    with pytest.raises(RegistryError):
        Registry.from_dict({"records": []})


def test_registry_rejects_invalid_record():
    with pytest.raises(RegistryError):
        Registry.from_dict({"records": [{"model_id": "x"}]})


def test_registry_save_round_trip(test_registry, tmp_path):
    target = tmp_path / "registry.json"
    test_registry.save(target)
    reloaded = Registry.load(target)
    assert set(reloaded.records) == set(test_registry.records)
    assert reloaded.aliases == test_registry.aliases
    assert reloaded.freshness_days == test_registry.freshness_days


def test_unverified_retired_record_keeps_critical_status_without_timestamp(fixed_now):
    record = _record(status="retired", source_status="unverified")
    del record["verified_at"]
    registry = Registry.from_dict({"records": [record]})

    alert = _alerts("acme-x-1", registry, fixed_now)[0]

    assert alert.status is LifecycleStatus.retired
    assert alert.severity is Severity.critical
    assert alert.source_status is SourceStatus.unverified
    assert alert.verified_at is None
    assert "no verified official source" in alert.message
