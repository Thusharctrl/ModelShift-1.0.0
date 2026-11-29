"""Approved official-source retrieval and normalisation.

Refreshing never deletes a fact: a failed fetch or an unparsable document marks the
affected records ``fetch_failed`` and keeps the previously verified status, dates and
excerpt. Live network access is opt-in, whitelisted and sampled from the same parsers as
the saved fixtures.
"""

from __future__ import annotations

import html as html_module
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from .errors import SourceFetchError
from .lifecycle import Registry
from .models import (
    LifecycleSource,
    LifecycleStatus,
    SourceStatus,
    iso,
)
from .redact import redact

#: Official lifecycle documentation hosts ModelShift is willing to call.
ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
        "developers.openai.com",
        "platform.openai.com",
        "openai.com",
        "docs.anthropic.com",
        "platform.claude.com",
        "www.anthropic.com",
        "anthropic.com",
        "ai.google.dev",
        "cloud.google.com",
        "deepmind.google",
    }
)

_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)\b.*?</\1>")
_TAG_RE = re.compile(r"(?s)<[^>]+>")
_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

_STATUS_RULES: tuple[tuple[re.Pattern[str], LifecycleStatus], ...] = (
    (
        re.compile(
            r"(?i)(?:will be|is being|scheduled for|plans? to be)\s+"
            r"(?:retired|shut ?down|discontinued|removed)"
        ),
        LifecycleStatus.scheduled_for_retirement,
    ),
    (
        re.compile(r"(?i)(?:has been |was |is )?(?:retired|shut ?down|discontinued|no longer available)"),
        LifecycleStatus.retired,
    ),
    (re.compile(r"(?i)\bdeprecat\w*"), LifecycleStatus.deprecated),
    (re.compile(r"(?i)\b(?:generally available|still available|active)\b"), LifecycleStatus.active),
)


@dataclass
class Fact:
    """One lifecycle statement extracted from an official source."""

    model_id: str
    status: LifecycleStatus
    announced_at: str | None = None
    shutdown_at: str | None = None
    replacement_id: str | None = None
    excerpt: str | None = None


@dataclass
class RefreshOutcome:
    updated: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    failed_sources: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    fetched: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "updated": self.updated,
            "unverified": self.unverified,
            "failed_sources": self.failed_sources,
            "fetched": self.fetched,
            "notices": self.notices,
        }


def is_whitelisted(url: str) -> bool:
    match = re.match(r"(?i)^https://([^/]+)/", url + "/")
    if not match:
        return False
    host = match.group(1).lower()
    return host in ALLOWED_HOSTS


def default_fetcher(url: str, timeout: float = 10.0) -> str:
    """Fetch a whitelisted official URL with a bounded timeout."""
    if not is_whitelisted(url):
        raise SourceFetchError(f"refusing to fetch non-whitelisted source: {url}")
    import httpx

    try:
        response = httpx.get(
            url,
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "ModelShift/lifecycle-check"},
        )
        response.raise_for_status()
    except Exception as exc:  # httpx raises several unrelated types
        raise SourceFetchError(f"could not retrieve {url}: {exc}") from exc
    return response.text


def html_to_text(document: str) -> str:
    without_scripts = _SCRIPT_STYLE_RE.sub(" ", document)
    text = _TAG_RE.sub(" ", without_scripts)
    text = html_module.unescape(text)
    text = _WHITESPACE_RE.sub(" ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def _sentences(text: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return []
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", normalized) if part.strip()]


def parse_html_keyword(document: str, model_ids: Iterable[str]) -> list[Fact]:
    """Extract statements about known model IDs from an official HTML snapshot.

    Statements are evaluated per sentence so that two models mentioned in adjacent
    sentences cannot inherit each other's lifecycle status.
    """
    text = html_to_text(document) if "<" in document else document
    sentences = _sentences(text)
    facts: list[Fact] = []
    for model_id in model_ids:
        # Do not merge neighbouring sentences: this was capable of assigning a date,
        # replacement, or status belonging to another ID.  A source can be parsed only
        # when one sentence makes an explicit, non-negated statement about this exact ID.
        matching = [s for s in sentences if model_id.lower() in s.lower()]
        candidates: list[Fact] = []
        for sentence in matching:
            lowered = sentence.lower()
            if re.search(r"\b(?:not|no longer)\s+(?:deprecated|retired|shut ?down|active)", lowered):
                continue
            status: LifecycleStatus | None = None
            for pattern, candidate in _STATUS_RULES:
                if pattern.search(sentence):
                    status = candidate
                    break
            if status is None:
                continue
            # A date is lifecycle evidence only when grammatically coupled to a
            # retirement/shutdown phrase, never merely because it appears nearby.
            shutdown_match = re.search(
                r"(?i)(?:retired|shut ?down|discontinued|removed)(?:\s+on|\s+by|\s+at)?\s+(\d{4}-\d{2}-\d{2})",
                sentence,
            )
            replacement_match = re.search(
                r"(?i)(?:migrate|move|upgrade)\s+to\s+`?([a-z][a-z0-9._-]+)`?",
                sentence,
            )
            candidates.append(Fact(
                model_id=model_id, status=status,
                shutdown_at=shutdown_match.group(1) if shutdown_match else None,
                replacement_id=replacement_match.group(1) if replacement_match else None,
                excerpt=sentence[:400],
            ))
        if candidates:
            # Conflicting statements are deliberately rejected; refresh marks the
            # record unverified rather than selecting an arbitrary sentence.
            if len({(fact.status, fact.shutdown_at, fact.replacement_id) for fact in candidates}) == 1:
                facts.append(candidates[0])
    return facts


def parse_structured_json(document: str) -> list[Fact]:
    """Parse the ``{"models": [...]}`` structured lifecycle format."""
    try:
        data = json.loads(document)
    except json.JSONDecodeError as exc:
        raise SourceFetchError(f"structured source is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise SourceFetchError("structured source must be an object with a 'models' list")
    facts: list[Fact] = []
    for entry in data["models"]:
        if not isinstance(entry, dict) or not entry.get("model_id") or not entry.get("status"):
            raise SourceFetchError("structured source entries need 'model_id' and 'status'")
        try:
            status = LifecycleStatus(str(entry["status"]).strip().lower())
        except ValueError as exc:
            raise SourceFetchError(f"unsupported lifecycle status: {entry['status']}") from exc
        facts.append(
            Fact(
                model_id=str(entry["model_id"]),
                status=status,
                announced_at=entry.get("announced_at"),
                shutdown_at=entry.get("shutdown_at"),
                replacement_id=entry.get("replacement_id"),
                excerpt=entry.get("excerpt"),
            )
        )
    return facts


def parse_source(source: LifecycleSource, document: str) -> list[Fact]:
    if source.parser == "structured_json":
        return parse_structured_json(document)
    known = _known_model_ids(source)
    if not known:
        raise SourceFetchError(
            f"source '{source.source_id}' has no registry records to extract"
        )
    return parse_html_keyword(document, known)


def _known_model_ids(source: LifecycleSource) -> list[str]:
    current = _CURRENT_REGISTRY.get()
    if current is None:
        return []
    return [record.model_id for record in current.records_for_source(source.source_id)]


class _RegistryContext:
    """Holds the registry being refreshed so parsers can look up known model IDs."""

    def __init__(self) -> None:
        self.registry: Registry | None = None

    def get(self) -> Registry | None:
        return self.registry

    def set(self, registry: Registry | None) -> None:
        self.registry = registry


_CURRENT_REGISTRY = _RegistryContext()


def _read_source_text(
    source: LifecycleSource,
    registry: Registry,
    *,
    allow_network: bool,
    timeout: float,
    fetcher: Callable[[str], str],
) -> str:
    if source.snapshot_path:
        base = registry.path.parent if registry.path else Path.cwd()
        snapshot = Path(source.snapshot_path)
        if not snapshot.is_absolute():
            snapshot = base / snapshot
        if not snapshot.is_file():
            raise SourceFetchError(f"snapshot not found for source '{source.source_id}': {snapshot}")
        try:
            return snapshot.read_text(encoding="utf-8")
        except OSError as exc:
            raise SourceFetchError(f"cannot read snapshot {snapshot}: {exc}") from exc
    if not allow_network:
        raise SourceFetchError(
            f"source '{source.source_id}' has no saved snapshot and live refresh is disabled"
        )
    return fetcher(source.url)


def refresh_registry(
    registry: Registry,
    *,
    allow_network: bool = False,
    timeout: float = 10.0,
    now: datetime | None = None,
    fetcher: Callable[[str], str] | None = None,
) -> RefreshOutcome:
    """Refresh lifecycle facts from the registry's approved sources.

    Every record that belongs to a source is updated on success, left unverified when the
    document no longer mentions it, or preserved and marked ``fetch_failed`` on failure.
    """
    moment = now or datetime.now(timezone.utc)
    stamp = iso(moment)
    outcome = RefreshOutcome()
    fetch = fetcher or (lambda url: default_fetcher(url, timeout=timeout))

    # Phase 1: read and parse every approved source. Failures are recorded but never
    # remove previously stored facts.
    parsed: dict[str, dict[str, Fact]] = {}
    _CURRENT_REGISTRY.set(registry)
    try:
        for source in registry.sources:
            try:
                document = _read_source_text(
                    source,
                    registry,
                    allow_network=allow_network,
                    timeout=timeout,
                    fetcher=fetch,
                )
                facts = parse_source(source, document)
            except SourceFetchError as exc:
                outcome.failed_sources.append(source.source_id)
                outcome.notices.append(str(exc))
                for record in registry.records_for_source(source.source_id):
                    record.source_status = SourceStatus.fetch_failed
                    record.last_attempt_at = stamp
                    record.notes = redact(f"last refresh failed: {exc}")[:400]
                continue
            parsed[source.source_id] = {fact.model_id.lower(): fact for fact in facts}
            outcome.fetched.append(source.source_id)
            if not facts:
                outcome.notices.append(
                    f"source '{source.source_id}' contained no lifecycle statements"
                )
    finally:
        _CURRENT_REGISTRY.set(None)

    # Phase 2: apply each record's own (primary) source and flag disagreements between
    # approved sources for review.
    for source in registry.sources:
        if source.source_id not in parsed:
            continue
        source_facts = parsed[source.source_id]
        for record in registry.records_for_source(source.source_id):
            key = record.model_id.lower()
            primary = source_facts.get(key)
            others = [
                (source_id, facts[key])
                for source_id, facts in parsed.items()
                if source_id != source.source_id and key in facts
            ]
            if primary is None:
                record.source_status = SourceStatus.unverified
                record.last_attempt_at = stamp
                record.notes = (
                    "the refreshed source no longer states this model's lifecycle status; "
                    "previous facts retained"
                )
                if others:
                    record.conflict = True
                    record.conflict_note = "other approved sources state: " + "; ".join(
                        f"{source_id}: {fact.status.value}" for source_id, fact in others
                    )
                outcome.unverified.append(record.model_id)
                continue

            record.status = primary.status
            record.announced_at = primary.announced_at
            record.shutdown_at = primary.shutdown_at
            record.replacement_id = primary.replacement_id
            if primary.excerpt:
                record.excerpt = redact(primary.excerpt)
            record.verified_at = stamp
            record.last_attempt_at = stamp
            record.source_status = SourceStatus.ok
            record.notes = None
            statuses = {primary.status} | {fact.status for _, fact in others}
            if len(statuses) > 1:
                record.conflict = True
                record.conflict_note = "; ".join(
                    f"{source_id}: {fact.status.value}"
                    for source_id, fact in [(source.source_id, primary), *others]
                )
            else:
                record.conflict = False
                record.conflict_note = None
            outcome.updated.append(record.model_id)

        registered = {record.model_id.lower() for record in registry.records.values()}
        unmatched = sorted(
            fact.model_id for key, fact in source_facts.items() if key not in registered
        )
        if unmatched:
            outcome.notices.append(
                f"source '{source.source_id}' mentioned unregistered models: "
                + ", ".join(unmatched[:5])
            )

    registry.updated_at = stamp
    return outcome


__all__ = [
    "ALLOWED_HOSTS",
    "Fact",
    "RefreshOutcome",
    "default_fetcher",
    "html_to_text",
    "is_whitelisted",
    "parse_html_keyword",
    "parse_source",
    "parse_structured_json",
    "refresh_registry",
]
