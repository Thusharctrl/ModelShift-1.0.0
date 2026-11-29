"""Official-source parsing, refresh behaviour and failure preservation."""

from __future__ import annotations

import pytest

from modelshift.errors import SourceFetchError
from modelshift.lifecycle import Registry
from modelshift.models import LifecycleStatus, SourceStatus, iso
from modelshift.sources import (
    default_fetcher,
    is_whitelisted,
    parse_html_keyword,
    parse_source,
    parse_structured_json,
    refresh_registry,
)


def test_whitelist_only_accepts_official_hosts():
    assert is_whitelisted("https://developers.openai.com/api/docs/deprecations")
    assert is_whitelisted("https://docs.anthropic.com/en/docs/about-claude/model-deprecations")
    assert is_whitelisted("https://ai.google.dev/gemini-api/docs/deprecations")
    assert not is_whitelisted("https://example.com/openai/deprecations")
    assert not is_whitelisted("http://developers.openai.com/api/docs/deprecations")
    assert not is_whitelisted("https://not-openai.com/deprecations")

    with pytest.raises(SourceFetchError):
        default_fetcher("https://example.com/not-official")


def test_html_parser_reads_each_model_from_its_own_sentence(fixtures_dir):
    document = (fixtures_dir / "registries" / "acme-html-snapshot.html").read_text(
        encoding="utf-8"
    )
    facts = {
        fact.model_id: fact
        for fact in parse_html_keyword(
            document, ["acme-legacy-1000", "acme-scheduled-500", "acme-active-1"]
        )
    }
    assert facts["acme-legacy-1000"].status is LifecycleStatus.retired
    assert facts["acme-legacy-1000"].shutdown_at == "2026-01-15"
    assert facts["acme-scheduled-500"].status is LifecycleStatus.scheduled_for_retirement
    assert facts["acme-scheduled-500"].shutdown_at == "2026-11-20"
    assert facts["acme-active-1"].status is LifecycleStatus.active
    assert "script" not in facts["acme-scheduled-500"].excerpt.lower()


def test_html_parser_returns_nothing_for_unmentioned_models(fixtures_dir):
    document = (fixtures_dir / "registries" / "acme-html-snapshot.html").read_text(
        encoding="utf-8"
    )
    assert parse_html_keyword(document, ["acme-never-mentioned"]) == []


def test_structured_json_parser():
    document = (
        '{"models": [{"model_id": "acme-x-1", "status": "deprecated", '
        '"replacement_id": "acme-x-2", "excerpt": "use acme-x-2"}]}'
    )
    facts = parse_structured_json(document)
    assert len(facts) == 1
    assert facts[0].status is LifecycleStatus.deprecated
    assert facts[0].replacement_id == "acme-x-2"


def test_structured_json_parser_errors():
    with pytest.raises(SourceFetchError):
        parse_structured_json("not json")
    with pytest.raises(SourceFetchError):
        parse_structured_json('{"models": [{"model_id": "x"}]}')
    with pytest.raises(SourceFetchError):
        parse_structured_json('{"models": [{"model_id": "x", "status": "burned"}]}')


def test_parse_source_requires_registry_context(fixtures_dir):
    registry = Registry.load(fixtures_dir / "registries" / "test-registry.json")
    html_source = next(source for source in registry.sources if source.parser == "html_keyword")
    with pytest.raises(SourceFetchError):
        parse_source(html_source, "<html><body>no models</body></html>")


def test_refresh_updates_facts_and_preserves_failures(test_registry, fixed_now):
    before_missing = test_registry.records["acme-missing-4"].model_copy(deep=True)
    before_json = test_registry.records["acme-json-5"].model_copy(deep=True)

    outcome = refresh_registry(test_registry, allow_network=False, now=fixed_now)

    assert set(outcome.updated) >= {"acme-legacy-1000", "acme-scheduled-500"}
    assert test_registry.records["acme-scheduled-500"].status is LifecycleStatus.retired
    assert test_registry.records["acme-scheduled-500"].verified_at == iso(fixed_now)
    assert test_registry.updated_at == iso(fixed_now)

    assert "acme-dropped-6" in outcome.unverified
    assert (
        test_registry.records["acme-dropped-6"].source_status is SourceStatus.unverified
    )

    assert "acme-missing" in outcome.failed_sources
    missing = test_registry.records["acme-missing-4"]
    assert missing.source_status is SourceStatus.fetch_failed
    assert missing.status == before_missing.status
    assert missing.verified_at == before_missing.verified_at
    assert missing.excerpt == before_missing.excerpt

    assert "acme-json" in outcome.failed_sources
    broken = test_registry.records["acme-json-5"]
    assert broken.source_status is SourceStatus.fetch_failed
    assert broken.status == before_json.status
    assert broken.excerpt == before_json.excerpt


def test_refresh_without_snapshot_or_network_keeps_previous_facts(fixtures_dir, tmp_path):
    registry = Registry.load(fixtures_dir / "registries" / "test-registry.json")
    registry.sources = [
        source
        for source in registry.sources
        if source.source_id == "acme-deprecations"
    ]
    registry.sources[0].snapshot_path = None
    outcome = refresh_registry(registry, allow_network=False)
    assert "acme-deprecations" in outcome.failed_sources
    assert all(
        record.source_status is SourceStatus.fetch_failed
        for record in registry.records_for_source("acme-deprecations")
    )
