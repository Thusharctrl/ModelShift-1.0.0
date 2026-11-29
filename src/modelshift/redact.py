"""Best-effort redaction of credentials before anything reaches a log, report or database.

The PRD (NFR-02) forbids keys, authorization headers and likely secrets in reports or
console output, so every string that leaves the scanner/runner passes through here.
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = (
    # Provider-style key prefixes. The numeric group is the part to replace.
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,})"), 1),
    (re.compile(r"\b(AIza[0-9A-Za-z_\-]{16,})"), 1),
    (re.compile(r"\b((?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{16,})"), 1),
    (re.compile(r"\b(AKIA[0-9A-Z]{12,})"), 1),
    (re.compile(r"\b(xox[baprs]-[A-Za-z0-9\-]{8,})"), 1),
    (re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._\-]{12,})"), 2),
    (
        re.compile(
            r"(?i)\b((?:api[_-]?key|access[_-]?key|secret[_-]?key|secret|token|password|passwd)"
            r"[\"']?\s*[:=]\s*[\"']?)([A-Za-z0-9._\-/+]{8,})"
        ),
        2,
    ),
    (
        re.compile(
            r"(?i)\b(AUTHORIZATION[\"']?\s*[:=]\s*[\"']?)([A-Za-z0-9._\-/+]{8,})"
        ),
        2,
    ),
)


def redact(value: str | None) -> str | None:
    """Replace likely credentials in ``value`` with ``[REDACTED]``."""
    if value is None:
        return None
    out = value
    for pattern, group in _PATTERNS:
        def _sub(match: re.Match[str], group: int = group) -> str:
            groups = list(match.groups())
            groups[group - 1] = REDACTED
            return match.group(0).replace(match.group(group), REDACTED, 1)

        out = pattern.sub(_sub, out)
    return out


def redact_obj(value: Any) -> Any:
    """Recursively redact strings inside JSON-like data."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: redact_obj(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_obj(item) for item in value]
    return value


def contains_likely_secret(value: str | None) -> bool:
    """True when ``value`` still looks like it carries a credential."""
    if not value:
        return False
    return redact(value) != value
