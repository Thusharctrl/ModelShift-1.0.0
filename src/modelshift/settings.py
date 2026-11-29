"""Settings loaded from ``modelshift.yaml`` (all fields optional)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .errors import ConfigError

DEFAULT_EXCLUDES: tuple[str, ...] = (
    ".git/**",
    ".hg/**",
    ".svn/**",
    ".venv/**",
    "venv/**",
    "env/**",
    "ENV/**",
    "__pycache__/**",
    "node_modules/**",
    "vendor/**",
    "dist/**",
    "build/**",
    ".mypy_cache/**",
    ".pytest_cache/**",
    ".ruff_cache/**",
    ".tox/**",
    ".eggs/**",
    ".idea/**",
    ".vscode/**",
    ".modelshift/**",
    "site-packages/**",
    "htmlcov/**",
)

CONFIG_FILENAMES: tuple[str, ...] = ("modelshift.yaml", "modelshift.yml", ".modelshift.yaml")


class ScanSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    include: list[str] = Field(default_factory=lambda: ["*"])
    exclude: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDES))
    allow_env_example: bool = True
    follow_symlinks: bool = False
    max_file_bytes: int = 2_000_000

    @field_validator("max_file_bytes")
    @classmethod
    def _positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("max_file_bytes must be positive")
        return value


class LifecycleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    registry: str | None = Field(
        default=None, description="Registry file; defaults to the refreshed copy, else bundled."
    )
    freshness_days: int = 90
    near_match_ratio: float = 0.9
    critical_statuses: list[str] = Field(default_factory=lambda: ["retired"])
    critical_window_days: int = 30
    fail_on_unverified: bool = False

    @field_validator("near_match_ratio")
    @classmethod
    def _ratio(cls, value: float) -> float:
        if not 0.5 <= value <= 1.0:
            raise ValueError("near_match_ratio must be between 0.5 and 1.0")
        return value


class ReportSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    redact: bool = True
    include_snippets: bool = True
    include_outputs: bool = True
    max_output_chars: int = 4000


class CiSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fail_on_critical: bool = True
    fail_on_stale: bool = False
    fail_on_regression: bool = True
    max_failed_cases: int = 0


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    state_dir: str = ".modelshift"
    scan: ScanSettings = Field(default_factory=ScanSettings)
    lifecycle: LifecycleSettings = Field(default_factory=LifecycleSettings)
    report: ReportSettings = Field(default_factory=ReportSettings)
    ci: CiSettings = Field(default_factory=CiSettings)
    config_path: str | None = Field(default=None, exclude=True)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in config file {path}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"config file {path} must contain a mapping at the top level")
    return data


def load_settings(path: Path | str | None = None) -> Settings:
    """Load settings from an explicit path, or return defaults."""
    if path is None:
        return Settings()
    config_path = Path(path).expanduser()
    if not config_path.is_file():
        raise ConfigError(f"config file not found: {config_path}")
    data = _read_yaml(config_path)
    try:
        settings = Settings.model_validate(data)
    except Exception as exc:  # pydantic ValidationError carries the detail
        raise ConfigError(f"invalid config file {config_path}:\n{exc}") from exc
    settings.config_path = str(config_path)
    return settings


def discover_settings(repo_path: Path, explicit: Path | str | None = None) -> Settings:
    """Explicit ``--config`` wins, else the first conventional file in the repo root."""
    if explicit is not None:
        return load_settings(explicit)
    for name in CONFIG_FILENAMES:
        candidate = repo_path / name
        if candidate.is_file():
            return load_settings(candidate)
    return Settings()


def settings_hash(settings: Settings) -> str:
    payload = json.dumps(settings.model_dump(mode="json"), sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
