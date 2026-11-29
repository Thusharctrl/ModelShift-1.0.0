"""Shared fixtures for the ModelShift test suite."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from modelshift.lifecycle import Registry
from modelshift.manifest import load_suite
from modelshift.models import (
    Confidence,
    DependencyFinding,
    ReviewState,
)
from modelshift.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


@pytest.fixture(scope="session")
def project_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def sample_project() -> Path:
    return FIXTURES / "sample-project"


@pytest.fixture
def suites_dir() -> Path:
    return FIXTURES / "suites"


@pytest.fixture
def default_settings() -> Settings:
    return Settings()


@pytest.fixture
def test_registry() -> Registry:
    return Registry.load(FIXTURES / "registries" / "test-registry.json")


@pytest.fixture
def fixed_now() -> datetime:
    return datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def valid_suite():
    return load_suite(FIXTURES / "suites" / "valid-suite.yaml")


@pytest.fixture
def clean_suite():
    return load_suite(FIXTURES / "suites" / "clean-suite.yaml")


@pytest.fixture
def expected_findings() -> dict:
    path = FIXTURES / "sample-project-expected.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def cli_state(tmp_path: Path) -> list[str]:
    return ["--state-dir", str(tmp_path / "state")]


def make_finding(model_id: str, **overrides) -> DependencyFinding:
    data = {
        "path": "app/service.py",
        "line": 12,
        "provider": "openai",
        "model_id": model_id,
        "value": model_id,
        "key": "model",
        "detection_type": "sdk_call",
        "method": "ast",
        "confidence": Confidence.high,
        "review_state": ReviewState.confirmed,
        "snippet": f'model="{model_id}"',
    }
    data.update(overrides)
    return DependencyFinding(**data)
