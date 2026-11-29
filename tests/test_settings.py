"""Configuration loading, discovery and validation."""

from __future__ import annotations

import pytest
import yaml

from modelshift.errors import ConfigError
from modelshift.settings import Settings, discover_settings, load_settings, settings_hash


def test_documented_example_config_is_valid(project_root):
    data = yaml.safe_load(
        (project_root / "modelshift.example.yaml").read_text(encoding="utf-8")
    )
    settings = Settings.model_validate(data)
    assert settings.lifecycle.freshness_days == 90
    assert settings.lifecycle.critical_statuses == ["retired"]
    assert settings.scan.allow_env_example is True
    assert settings.scan.max_file_bytes == 2_000_000
    assert settings.report.max_output_chars == 4000
    assert settings.ci.max_failed_cases == 0
    assert settings.state_dir == ".modelshift"


def test_defaults_are_safe():
    settings = Settings()
    assert settings.version == 1
    assert settings.report.redact is True
    assert settings.scan.follow_symlinks is False
    assert settings.lifecycle.fail_on_unverified is False
    assert settings.ci.fail_on_regression is True


def test_unknown_key_is_rejected(tmp_path):
    path = tmp_path / "modelshift.yaml"
    path.write_text("version: 1\nunknown_section:\n  x: 1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown_section"):
        load_settings(path)


def test_invalid_value_is_rejected(tmp_path):
    path = tmp_path / "modelshift.yaml"
    path.write_text("lifecycle:\n  near_match_ratio: 2.0\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="near_match_ratio"):
        load_settings(path)


def test_missing_config_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "nope.yaml")


def test_empty_config_file_uses_defaults(tmp_path):
    path = tmp_path / "modelshift.yaml"
    path.write_text("", encoding="utf-8")
    settings = load_settings(path)
    assert settings.scan.allow_env_example is True


def test_discovery_finds_repository_config(tmp_path):
    (tmp_path / "modelshift.yaml").write_text(
        "scan:\n  allow_env_example: false\n", encoding="utf-8"
    )
    settings = discover_settings(tmp_path)
    assert settings.scan.allow_env_example is False
    assert settings.config_path is not None
    assert settings.config_path.endswith("modelshift.yaml")


def test_explicit_config_wins_over_discovery(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "modelshift.yaml").write_text(
        "scan:\n  allow_env_example: false\n", encoding="utf-8"
    )
    explicit = tmp_path / "other.yaml"
    explicit.write_text("scan:\n  allow_env_example: true\n", encoding="utf-8")
    settings = discover_settings(repo, explicit)
    assert settings.scan.allow_env_example is True


def test_settings_hash_is_stable_and_content_sensitive():
    first = Settings()
    second = Settings()
    assert settings_hash(first) == settings_hash(second)
    second.scan.allow_env_example = False
    assert settings_hash(first) != settings_hash(second)
