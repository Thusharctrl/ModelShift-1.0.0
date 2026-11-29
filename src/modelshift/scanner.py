"""Static-only repository scanner.

The scanned project is never imported, executed or shell-invoked (NFR-01). Python files
are read with :mod:`ast` plus :mod:`tokenize`; configuration files with their standard
parsers. Every finding records where it came from and how certain it is.
"""

from __future__ import annotations

import ast
import fnmatch
import io
import os
import re
import time
import tokenize
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .configfiles import scan_config
from .errors import UsageError
from .models import (
    Confidence,
    DependencyFinding,
    LifecycleAlert,
    Provider,
    ReviewState,
    ScanResult,
    ScanStats,
    utcnow,
)
from .patterns import (
    DEPLOYMENT_KEYS,
    MODEL_FAMILY_HINT,
    MODEL_KEYS,
    POSITIONAL_MODEL_CTORS,
    infer_provider,
    is_model_key,
    looks_like_model_id,
    provider_from_dotted_name,
)
from .redact import redact
from .settings import Settings, settings_hash

SUFFIX_KINDS: dict[str, str] = {
    ".py": "python",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
}

ENV_EXAMPLE_NAMES: frozenset[str] = frozenset(
    {".env.example", ".env.sample", ".env.template", "env.example", "example.env"}
)

EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        "vendor",
        "dist",
        "build",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".eggs",
        "htmlcov",
        ".modelshift",
        "site-packages",
        ".idea",
        ".vscode",
    }
)

_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")
_SECRET_NAMES = frozenset(
    {".env", ".npmrc", ".netrc", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials.json"}
)
_MODEL_CONTEXT_RE = re.compile(
    r"(?i)\b(?:model|model_name|model_id|llm_model|deployment|engine)\b"
)
_ASSIGN_BEFORE_STRING_RE = re.compile(r"(?:=|:)\s*[rbuRBUfF]{0,2}$")


def _is_secret_file(name: str) -> bool:
    lowered = name.lower()
    if lowered in ENV_EXAMPLE_NAMES:
        return False
    if lowered == ".env" or lowered.startswith(".env."):
        return True
    if lowered.endswith(_SECRET_SUFFIXES):
        return True
    if lowered in _SECRET_NAMES:
        return True
    return lowered.endswith((".pem", ".key")) or (
        "secret" in lowered and lowered.endswith((".json", ".yaml", ".yml", ".toml", ".txt"))
    )


def kind_for_filename(name: str, allow_env_example: bool = True) -> str | None:
    """Return the scan kind for a file name, or ``None`` when it is unsupported."""
    lowered = name.lower()
    if lowered in ENV_EXAMPLE_NAMES or lowered.endswith(
        (".env.example", ".env.sample", ".env.template")
    ):
        return "env" if allow_env_example else None
    return SUFFIX_KINDS.get(Path(lowered).suffix)


def _dotted_name(node: ast.AST) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    if isinstance(current, ast.Call):
        inner = _dotted_name(current.func)
        return f"{inner}()" if inner else None
    return None


def _snippet(lines: list[str], line: int | None) -> str | None:
    if not line or not (1 <= line <= len(lines)):
        return None
    return lines[line - 1].strip()[:200]


def _provider_for_call(
    dotted: str | None, value: str | None, bindings: dict[str, Provider]
) -> Provider:
    if dotted:
        lowered = dotted.lower()
        if "azure" in lowered:
            return Provider.azure_openai
        provider = provider_from_dotted_name(dotted)
        if provider is not None:
            return provider
        root = lowered.split(".")[0]
        if root in bindings:
            return bindings[root]
    return infer_provider(value) or Provider.unknown


def _client_bindings(tree: ast.AST) -> dict[str, Provider]:
    """Track ``client = OpenAI()`` style assignments so provider inference can use them."""
    bindings: dict[str, Provider] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        if not isinstance(node.value, ast.Call):
            continue
        dotted = _dotted_name(node.value.func)
        provider = _provider_for_call(dotted, None, {})
        if provider is Provider.unknown or not dotted:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                bindings[target.id] = provider
    return bindings


class _PythonScanner:
    def __init__(self, text: str, path: str) -> None:
        self.text = text
        self.path = path
        self.lines = text.splitlines()
        self.findings: list[DependencyFinding] = []
        self.notices: list[str] = []
        self.claimed: set[tuple[int, str]] = set()
        self.tree: ast.AST | None = None
        self.bindings: dict[str, Provider] = {}

    # -- helpers -----------------------------------------------------------------
    def _add(
        self,
        *,
        line: int | None,
        column: int | None,
        provider: Provider,
        model_id: str | None,
        value: str | None,
        key: str | None,
        detection_type: str,
        method: str,
        confidence: Confidence,
        review_state: ReviewState,
    ) -> None:
        if model_id:
            self.claimed.add((line or 0, model_id))
        if value:
            self.claimed.add((line or 0, value))
        self.findings.append(
            DependencyFinding(
                path=self.path,
                line=line,
                column=column,
                provider=provider,
                model_id=model_id,
                value=value,
                key=key,
                detection_type=detection_type,  # type: ignore[arg-type]
                method=method,  # type: ignore[arg-type]
                confidence=confidence,
                review_state=review_state,
                snippet=_snippet(self.lines, line),
            )
        )

    def _handle_key_value(
        self,
        *,
        key: str,
        value_node: ast.AST,
        line: int | None,
        column: int | None,
        dotted: str | None,
        detection_type: str,
        method: str,
    ) -> None:
        lowered = key.lower()
        if isinstance(value_node, ast.Constant) and isinstance(value_node.value, str):
            raw = value_node.value.strip()
            provider = _provider_for_call(dotted, raw, self.bindings)
            model_like = looks_like_model_id(raw)
            if not model_like:
                if lowered in DEPLOYMENT_KEYS:
                    if provider is Provider.unknown and not MODEL_FAMILY_HINT.search(raw):
                        return
                elif provider is Provider.unknown and not MODEL_FAMILY_HINT.search(raw):
                    # ``model="default"`` style placeholders are review-only noise sink.
                    return
            self._add(
                line=line,
                column=column,
                provider=provider,
                model_id=raw if model_like else None,
                value=raw,
                key=key,
                detection_type=detection_type,
                method=method,
                confidence=Confidence.high if model_like else Confidence.medium,
                review_state=ReviewState.confirmed if model_like else ReviewState.review_candidate,
            )
            return

        # Dynamic expressions: record the unresolved reference instead of guessing.
        expression = re.sub(r"\s+", " ", ast.unparse(value_node))[:160]
        literals = [
            node.value
            for node in ast.walk(value_node)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and looks_like_model_id(node.value)
        ]
        for literal in literals:
            if (line or 0, literal) in self.claimed:
                continue
            self._add(
                line=line,
                column=column,
                provider=infer_provider(literal) or Provider.unknown,
                model_id=literal,
                value=literal,
                key=key,
                detection_type="model_constant",
                method=method,
                confidence=Confidence.low,
                review_state=ReviewState.review_candidate,
            )
        self._add(
            line=line,
            column=column,
            provider=_provider_for_call(dotted, None, self.bindings),
            model_id=None,
            value=expression,
            key=key,
            detection_type=detection_type,
            method=method,
            confidence=Confidence.low,
            review_state=ReviewState.unresolved,
        )

    # -- passes ------------------------------------------------------------------
    def scan(self) -> tuple[list[DependencyFinding], list[str]]:
        try:
            self.tree = ast.parse(self.text)
        except SyntaxError as exc:
            self.notices.append(
                f"{self.path}: Python syntax error at line {exc.lineno}; "
                "only token-level patterns were applied"
            )
        if self.tree is not None:
            self.bindings = _client_bindings(self.tree)
            for node in ast.walk(self.tree):
                if isinstance(node, ast.Call):
                    self._call(node)
                elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                    self._assignment(node)
                elif isinstance(node, ast.Dict):
                    self._dict(node)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self._defaults(node)
        self._token_pass()
        return self.findings, self.notices

    def _call(self, node: ast.Call) -> None:
        dotted = _dotted_name(node.func)
        for keyword in node.keywords:
            if keyword.arg is None or keyword.arg.lower() not in MODEL_KEYS:
                continue
            self._handle_key_value(
                key=keyword.arg,
                value_node=keyword.value,
                line=getattr(keyword.value, "lineno", node.lineno),
                column=getattr(keyword.value, "col_offset", node.col_offset),
                dotted=dotted,
                detection_type="sdk_call",
                method="ast",
            )
        called_name = _dotted_name(node.func) or ""
        positional = POSITIONAL_MODEL_CTORS.get(called_name.rsplit(".", 1)[-1])
        if positional is not None and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                raw = first.value.strip()
                provider = _provider_for_call(dotted, raw, self.bindings)
                self._add(
                    line=first.lineno,
                    column=first.col_offset,
                    provider=provider,
                    model_id=raw if looks_like_model_id(raw) else None,
                    value=raw,
                    key=None,
                    detection_type="positional_model_arg",
                    method="ast",
                    confidence=Confidence.high if looks_like_model_id(raw) else Confidence.medium,
                    review_state=(
                        ReviewState.confirmed
                        if looks_like_model_id(raw)
                        else ReviewState.review_candidate
                    ),
                )

    def _assignment(self, node: ast.Assign | ast.AnnAssign) -> None:
        value = node.value
        if value is None:
            return
        # ``model = GenerativeModel("gemini-...")`` is already covered by the positional
        # constructor pass; treating the call as a dynamic value would duplicate it.
        if isinstance(value, ast.Call):
            call_name = _dotted_name(value.func) or ""
            if call_name.rsplit(".", 1)[-1] in POSITIONAL_MODEL_CTORS:
                return
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            name = target.id if isinstance(target, ast.Name) else None
            if not name or not _MODELISH_NAME_RE.search(name):
                continue
            self._handle_key_value(
                key=name,
                value_node=value,
                line=getattr(value, "lineno", node.lineno),
                column=getattr(value, "col_offset", node.col_offset),
                dotted=None,
                detection_type="model_constant",
                method="ast",
            )

    def _dict(self, node: ast.Dict) -> None:
        for key_node, value_node in zip(node.keys, node.values):
            if not isinstance(key_node, ast.Constant) or not isinstance(key_node.value, str):
                continue
            if not is_model_key(key_node.value):
                continue
            self._handle_key_value(
                key=key_node.value,
                value_node=value_node,
                line=getattr(value_node, "lineno", key_node.lineno),
                column=getattr(value_node, "col_offset", key_node.col_offset),
                dotted=None,
                detection_type="config_key",
                method="ast",
            )

    def _defaults(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        args = [*node.args.posonlyargs, *node.args.args]
        for argument, default in zip(args[len(args) - len(node.args.defaults) :], node.args.defaults):
            if not isinstance(default, ast.Constant) or not isinstance(default.value, str):
                continue
            if not _MODELISH_NAME_RE.search(argument.arg):
                continue
            self._handle_key_value(
                key=argument.arg,
                value_node=default,
                line=default.lineno,
                column=default.col_offset,
                dotted=None,
                detection_type="model_constant",
                method="ast",
            )

    def _token_pass(self) -> None:
        """Catch model IDs in model-ish string literals the AST passes did not claim."""
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(self.text).readline))
        except (tokenize.TokenError, IndentationError):
            return
        for token in tokens:
            if token.type != tokenize.STRING:
                continue
            try:
                value = ast.literal_eval(token.string)
            except (ValueError, SyntaxError):
                continue
            if not isinstance(value, str):
                continue
            value = value.strip()
            if not looks_like_model_id(value):
                continue
            line_number, column = token.start
            if (line_number, value) in self.claimed:
                continue
            line_text = self.lines[line_number - 1] if line_number <= len(self.lines) else ""
            if not _MODEL_CONTEXT_RE.search(line_text):
                continue
            if not _ASSIGN_BEFORE_STRING_RE.search(line_text[:column]):
                continue
            self._add(
                line=line_number,
                column=column,
                provider=infer_provider(value) or Provider.unknown,
                model_id=value,
                value=value,
                key=None,
                detection_type="string_literal",
                method="tokenize",
                confidence=Confidence.medium,
                review_state=ReviewState.confirmed,
            )


_MODELISH_NAME_RE = re.compile(r"(?i)(?:^|_)(?:model|deployment|engine)(?:$|_)")


def scan_python(text: str, path: str) -> tuple[list[DependencyFinding], list[str]]:
    return _PythonScanner(text, path).scan()


def scan_text(text: str, path: str, kind: str) -> tuple[list[DependencyFinding], list[str]]:
    """Scan one file's text. ``kind`` is ``python``, ``json``, ``yaml``, ``toml`` or ``env``."""
    if kind == "python":
        return scan_python(text, path)
    return scan_config(text, path, kind)


@dataclass
class _WalkStats:
    skipped: int = 0
    reasons: dict[str, int] = field(default_factory=dict)
    examples: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)

    def skip(self, reason: str, rel_path: str) -> None:
        self.skipped += 1
        self.reasons[reason] = self.reasons.get(reason, 0) + 1
        if len(self.examples) < 25:
            self.examples.append(f"{rel_path} ({reason})")


def _matches_globs(rel_path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(rel_path, pattern) for pattern in patterns)


def _decode(data: bytes) -> str | None:
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = data.decode("utf-8", errors="replace")
        except UnicodeError:  # pragma: no cover - defensive
            return None
        if text.count("\ufffd") > max(8, len(text) // 100):
            return None
        return text


def scan_repository(root: Path | str, settings: Settings) -> ScanResult:
    """Scan a directory tree. Raises :class:`UsageError` for unusable paths."""
    started = time.perf_counter()
    repo = Path(root).expanduser()
    if not repo.exists():
        raise UsageError(f"path does not exist: {repo}")
    if not repo.is_dir():
        raise UsageError(f"expected a directory to scan, got a file: {repo}")
    repo = repo.resolve()
    stats = _WalkStats()
    findings: list[DependencyFinding] = []
    files_scanned = 0
    scan_options = settings.scan

    # ``os.walk(..., followlinks=False)`` only protects directory links.  A file
    # symlink is still returned in ``filenames`` and Path.read_bytes() follows it,
    # so links must be handled explicitly below.  When links are enabled retain a
    # resolved-directory set: os.walk otherwise loops forever on a -> ../a.
    walked_directories: set[Path] = set()
    for dirpath, dirnames, filenames in os.walk(
        repo, followlinks=scan_options.follow_symlinks, onerror=lambda exc: stats.notices.append(str(exc))
    ):
        resolved_dir = Path(dirpath).resolve()
        if resolved_dir in walked_directories:
            dirnames[:] = []
            continue
        walked_directories.add(resolved_dir)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in EXCLUDED_DIR_NAMES
            and not _matches_globs(
                (Path(dirpath) / name).relative_to(repo).as_posix() + "/",
                scan_options.exclude,
            )
            and not _matches_globs(
                (Path(dirpath) / name).relative_to(repo).as_posix(),
                scan_options.exclude,
            )
        )
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            rel_path = path.relative_to(repo).as_posix()
            if path.is_symlink() and not scan_options.follow_symlinks:
                stats.skip("symlink (following disabled)", rel_path)
                continue
            include = scan_options.include or ["*"]
            if not _matches_globs(rel_path, include):
                stats.skip("not included", rel_path)
                continue
            if _matches_globs(rel_path, scan_options.exclude):
                stats.skip("excluded", rel_path)
                continue
            if _is_secret_file(filename):
                stats.skip("secret-bearing file", rel_path)
                continue
            kind = kind_for_filename(filename, scan_options.allow_env_example)
            if kind is None:
                stats.unsupported.append(rel_path)
                stats.skip("unsupported file type", rel_path)
                continue
            try:
                size = path.stat().st_size
            except OSError as exc:
                stats.notices.append(f"{rel_path}: {exc}")
                stats.skip("unreadable", rel_path)
                continue
            if size > scan_options.max_file_bytes:
                stats.skip("file too large", rel_path)
                continue
            try:
                data = path.read_bytes()
            except OSError as exc:
                stats.notices.append(f"{rel_path}: {exc}")
                stats.skip("unreadable", rel_path)
                continue
            text = _decode(data)
            if text is None:
                stats.skip("binary or undecodable", rel_path)
                continue
            file_findings, notices = scan_text(text, rel_path, kind)
            findings.extend(file_findings)
            stats.notices.extend(notices)
            files_scanned += 1

    deduped: dict[tuple, DependencyFinding] = {}
    for finding in findings:
        key = (
            finding.path,
            finding.line,
            finding.value,
            finding.detection_type,
        )
        deduped.setdefault(key, finding)
    ordered = sorted(
        deduped.values(),
        key=lambda f: (
            f.path,
            f.line or 0,
            (f.model_id or f.value or "").lower(),
            f.detection_type,
        ),
    )
    for finding in ordered:
        if settings.report.redact:
            finding.snippet = redact(finding.snippet)
            finding.value = redact(finding.value)

    finished = time.perf_counter()
    stats_by_provider: dict[str, int] = {}
    for finding in ordered:
        stats_by_provider[finding.provider.value] = (
            stats_by_provider.get(finding.provider.value, 0) + 1
        )
    scan_stats = ScanStats(
        files_scanned=files_scanned,
        files_skipped=stats.skipped,
        findings=len(ordered),
        confirmed=sum(1 for f in ordered if f.review_state is ReviewState.confirmed),
        review_candidates=sum(1 for f in ordered if f.review_state is ReviewState.review_candidate),
        unresolved=sum(1 for f in ordered if f.review_state is ReviewState.unresolved),
        duration_ms=round((finished - started) * 1000, 1),
        by_provider=stats_by_provider,
    )
    return ScanResult(
        scan_id=uuid.uuid4().hex[:12],
        repo_path=str(repo),
        started_at=utcnow(),
        finished_at=utcnow(),
        tool_version=__version__,
        config_hash=settings_hash(settings),
        findings=ordered,
        alerts=[],
        stats=scan_stats,
        skipped=[],
        skipped_examples=stats.examples,
        skipped_reasons=stats.reasons,
        unsupported_files=stats.unsupported[:50],
        notices=stats.notices,
    )


def finalize_stats(scan: ScanResult, alerts: list[LifecycleAlert]) -> ScanStats:
    """Attach alert counts and the scanned-file total to a scan."""
    stats = scan.stats
    stats.by_status = {}
    for alert in alerts:
        stats.by_status[alert.status.value] = stats.by_status.get(alert.status.value, 0) + 1
    scan.alerts = alerts
    return stats
