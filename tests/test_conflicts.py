"""Conflicting lifecycle statements from approved sources must be visible."""

from __future__ import annotations

import json

from conftest import make_finding
from modelshift.lifecycle import Registry, evaluate_findings
from modelshift.models import LifecycleStatus, Severity
from modelshift.settings import LifecycleSettings
from modelshift.sources import refresh_registry

MODEL = "acme-dual-1"


def _registry(tmp_path, status_a: str, status_b: str) -> Registry:
    (tmp_path / "a.json").write_text(
        json.dumps({"models": [{"model_id": MODEL, "status": status_a, "excerpt": "from A"}]}),
        encoding="utf-8",
    )
    (tmp_path / "b.json").write_text(
        json.dumps({"models": [{"model_id": MODEL, "status": status_b, "excerpt": "from B"}]}),
        encoding="utf-8",
    )
    data = {
        "registry_id": "conflict-fixture",
        "records": [
            {
                "model_id": MODEL,
                "provider": "openai",
                "status": "unknown",
                "source_url": "https://example.com/a",
                "source_id": "source-a",
                "verified_at": "2026-09-01T00:00:00Z",
            }
        ],
        "sources": [
            {
                "source_id": "source-a",
                "url": "https://example.com/a",
                "title": "Source A",
                "publisher": "openai",
                "parser": "structured_json",
                "snapshot_path": "a.json",
            },
            {
                "source_id": "source-b",
                "url": "https://example.com/b",
                "title": "Source B",
                "publisher": "openai",
                "parser": "structured_json",
                "snapshot_path": "b.json",
            },
        ],
    }
    return Registry.from_dict(data, path=tmp_path / "registry.json")


def test_disagreeing_sources_are_flagged(tmp_path, fixed_now):
    registry = _registry(tmp_path, "active", "retired")
    refresh_registry(registry, allow_network=False, now=fixed_now)
    record = registry.records[MODEL]
    assert record.status is LifecycleStatus.active  # the record's own source wins
    assert record.conflict is True
    assert "source-b: retired" in (record.conflict_note or "")

    alerts = evaluate_findings(
        [make_finding(MODEL)], registry, LifecycleSettings(), now=fixed_now
    )
    assert alerts[0].conflict is True
    assert alerts[0].severity is Severity.warning
    assert "sources disagree" in alerts[0].message.lower()


def test_agreeing_sources_clear_a_previous_conflict(tmp_path, fixed_now):
    registry = _registry(tmp_path, "retired", "retired")
    refresh_registry(registry, allow_network=False, now=fixed_now)
    record = registry.records[MODEL]
    assert record.conflict is False
    assert record.conflict_note is None
    assert record.status is LifecycleStatus.retired
