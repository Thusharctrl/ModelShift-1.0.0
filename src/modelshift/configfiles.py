"""Parsers for JSON, YAML, TOML and opted-in example environment files."""

from __future__ import annotations

import json
import re
import tomllib
from typing import Any, Iterator

import yaml

from .models import (
    Confidence,
    DependencyFinding,
    DetectionType,
    Method,
    Provider,
    ReviewState,
)
from .patterns import (
    MODEL_FAMILY_HINT,
    MODEL_KEY_HINT,
    infer_provider,
    is_deployment_key,
    is_model_key,
    looks_like_model_id,
    provider_from_key,
)

SUPPORTED_CONFIG_KINDS = ("json", "yaml", "toml", "env")

_PLACEHOLDER_RE = re.compile(r"(?i)^(?:|changeme|change[_-]?me|your[_-].*|xxx+|<.*>|\$\{.*\}|todo|none|null)$")
_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
_TRAILING_COMMENT_RE = re.compile(r"\s+#.*$")


def _line_of(text: str, key: str, value: str | None = None) -> int | None:
    """Best-effort source line for a configuration key (structured parsers omit lines)."""
    first_match: int | None = None
    key_re = re.compile(
        r"(?:^|[\s{,\[\"'])" + re.escape(key) + r"[\"']?\s*[:=]", re.IGNORECASE
    )
    for number, line in enumerate(text.splitlines(), start=1):
        if key_re.search(line):
            if first_match is None:
                first_match = number
            if value is not None and value in line:
                return number
    return first_match


def _snippet(text: str, line: int | None) -> str | None:
    if not line:
        return None
    lines = text.splitlines()
    if 1 <= line <= len(lines):
        return lines[line - 1].strip()[:200]
    return None


def _provider_for_config(key_path: tuple[str, ...], value: str) -> Provider:
    joined = ".".join(part for part in key_path if part)
    return (
        provider_from_key(joined)
        or infer_provider(value)
        or Provider.unknown
    )


def _make_finding(
    *,
    text: str,
    path: str,
    key: str,
    key_path: tuple[str, ...],
    value: str,
    detection_type: DetectionType,
    method: Method,
) -> DependencyFinding | None:
    provider = _provider_for_config(key_path + (key,), value)
    model_like = looks_like_model_id(value)
    if not model_like and provider is Provider.unknown and not MODEL_FAMILY_HINT.search(value):
        # A deployment/engine key with a label that looks like no model at all is not a
        # usable finding; reporting it would flood the inventory with unrelated values.
        return None
    line = _line_of(text, key, value)
    if model_like:
        confidence, review = Confidence.high, ReviewState.confirmed
    else:
        confidence, review = Confidence.medium, ReviewState.review_candidate
    return DependencyFinding(
        path=path,
        line=line,
        provider=provider,
        model_id=value if model_like else None,
        value=value,
        key=key,
        detection_type=detection_type,
        method=method,
        confidence=confidence,
        review_state=review,
        snippet=_snippet(text, line),
    )


def _iter_pairs(data: Any, prefix: tuple[str, ...] = ()) -> Iterator[tuple[str, Any, tuple[str, ...]]]:
    if isinstance(data, dict):
        for key, value in data.items():
            if not isinstance(key, str):
                continue
            yield key, value, prefix
            if isinstance(value, (dict, list)):
                yield from _iter_pairs(value, prefix + (key,))
    elif isinstance(data, list):
        for index, item in enumerate(data):
            if isinstance(item, (dict, list)):
                yield from _iter_pairs(item, prefix + (str(index),))


def _scan_structured(
    text: str, path: str, data: Any, method: Method
) -> list[DependencyFinding]:
    findings: list[DependencyFinding] = []
    for key, value, prefix in _iter_pairs(data):
        if not isinstance(value, str) or not is_model_key(key):
            continue
        finding = _make_finding(
            text=text,
            path=path,
            key=key,
            key_path=prefix,
            value=value,
            detection_type="config_key",
            method=method,
        )
        if finding is not None:
            findings.append(finding)
    return findings


def scan_json(text: str, path: str) -> tuple[list[DependencyFinding], list[str]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], [f"{path}: invalid JSON ({exc.msg} at line {exc.lineno}); not scanned"]
    return _scan_structured(text, path, data, "config_parser"), []


def scan_yaml(text: str, path: str) -> tuple[list[DependencyFinding], list[str]]:
    try:
        documents = list(yaml.safe_load_all(text))
    except yaml.YAMLError as exc:
        return [], [f"{path}: invalid YAML ({exc}); not scanned"]
    findings: list[DependencyFinding] = []
    for document in documents:
        if document is not None:
            findings.extend(_scan_structured(text, path, document, "config_parser"))
    return findings, []


def scan_toml(text: str, path: str) -> tuple[list[DependencyFinding], list[str]]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return [], [f"{path}: invalid TOML ({exc}); not scanned"]
    return _scan_structured(text, path, data, "config_parser"), []


def scan_env_example(text: str, path: str) -> tuple[list[DependencyFinding], list[str]]:
    findings: list[DependencyFinding] = []
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_LINE_RE.match(raw_line)
        if not match:
            continue
        key, raw_value = match.group(1), match.group(2)
        if not MODEL_KEY_HINT.search(key):
            continue
        value = _TRAILING_COMMENT_RE.sub("", raw_value).strip().strip("\"'").strip()
        if not value or _PLACEHOLDER_RE.match(value):
            continue
        provider = provider_from_key(key) or infer_provider(value) or Provider.unknown
        model_like = looks_like_model_id(value)
        if not model_like and provider is Provider.unknown:
            continue
        findings.append(
            DependencyFinding(
                path=path,
                line=number,
                provider=provider,
                model_id=value if model_like else None,
                value=value,
                key=key,
                detection_type="env_example",
                method="env_parser",
                confidence=Confidence.high if model_like else Confidence.medium,
                review_state=ReviewState.confirmed if model_like else ReviewState.review_candidate,
                snippet=line[:200],
            )
        )
    return findings, []


def scan_config(
    text: str, path: str, kind: str
) -> tuple[list[DependencyFinding], list[str]]:
    """Dispatch to the parser for ``kind`` (json, yaml, toml or env)."""
    if kind == "json":
        return scan_json(text, path)
    if kind == "yaml":
        return scan_yaml(text, path)
    if kind == "toml":
        return scan_toml(text, path)
    if kind == "env":
        return scan_env_example(text, path)
    raise ValueError(f"unsupported config kind: {kind}")


__all__ = [
    "SUPPORTED_CONFIG_KINDS",
    "scan_config",
    "scan_env_example",
    "scan_json",
    "scan_toml",
    "scan_yaml",
    "is_deployment_key",
]
