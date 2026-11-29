"""ModelShift command line interface.

Commands: ``scan``, ``lifecycle check``, ``lifecycle refresh``, ``test`` and ``report``.
Exit codes are documented in ``docs/CLI.md`` and in ``--help``.
"""

from __future__ import annotations

import functools
import os
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import typer

from . import DISCLAIMER, __version__
from .adapters import ADAPTERS, build_adapter, resolve_api_key
from .errors import ConfigError, ModelShiftError, UsageError
from .exit_codes import (
    EXIT_CODE_DOC,
    EXIT_INTERNAL,
    EXIT_LIFECYCLE,
    EXIT_OK,
    EXIT_REGRESSION,
    EXIT_USAGE,
)
from .lifecycle import (
    Registry,
    bundled_registry_path,
    critical_alerts,
    evaluate_findings,
)
from .manifest import load_suite
from .models import LifecycleStatus, Severity, SourceStatus
from .reporting import (
    build_report_payload,
    render_json,
    run_payload,
    scan_payload,
    write_report,
)
from .runner import RecordedOutputs, run_suite
from .scanner import finalize_stats, scan_repository
from .settings import Settings, discover_settings
from .sources import refresh_registry
from .storage import StateStore

EXIT_LINES = "\n".join(f"  {code}  {text}" for code, text in EXIT_CODE_DOC.items())

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help=(
        "Find AI model dependencies, check their lifecycle evidence and test a migration.\n\n"
        "ModelShift is local-first: scanning never executes the target repository, and only "
        "an explicit `test --live` sends inputs to a provider.\n\n"
        "Exit codes:\n" + EXIT_LINES
    ),
)
lifecycle_app = typer.Typer(
    no_args_is_help=True,
    help="Check or refresh lifecycle evidence for detected models.",
)
app.add_typer(lifecycle_app, name="lifecycle")


@dataclass
class GlobalOptions:
    config: Optional[Path] = None
    state_dir: Optional[Path] = None


# --------------------------------------------------------------------------- helpers
def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"ModelShift {__version__}")
        raise typer.Exit(EXIT_OK)


@app.callback()
def _main_callback(
    ctx: typer.Context,
    config: Optional[Path] = typer.Option(
        None, "--config", help="Path to modelshift.yaml (default: discovered in the repository)."
    ),
    state_dir: Optional[Path] = typer.Option(
        None, "--state-dir", help="Directory for local state (default: .modelshift)."
    ),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the ModelShift version and exit.",
    ),
) -> None:
    ctx.obj = GlobalOptions(config=config, state_dir=state_dir)


def _guard(func: Callable[..., None]) -> Callable[..., None]:
    """Map expected failures onto documented exit codes."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        try:
            func(*args, **kwargs)
        except typer.Exit:
            raise
        except ModelShiftError as exc:
            typer.secho(f"error: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(exc.exit_code) from exc
        except KeyboardInterrupt:  # pragma: no cover - interactive
            typer.secho("interrupted", fg=typer.colors.YELLOW, err=True)
            raise typer.Exit(130) from None
        except Exception as exc:  # pragma: no cover - defensive
            typer.secho(f"internal error: {exc}", fg=typer.colors.RED, err=True)
            if os.environ.get("MODELSHIFT_DEBUG"):
                traceback.print_exc()
            raise typer.Exit(EXIT_INTERNAL) from exc

    return wrapper


def _settings_for(ctx: typer.Context, repo: Path) -> Settings:
    options: GlobalOptions = ctx.obj if isinstance(ctx.obj, GlobalOptions) else GlobalOptions()
    settings = discover_settings(repo, options.config)
    if options.state_dir is not None:
        settings.state_dir = str(options.state_dir)
    return settings


def _store(settings: Settings) -> StateStore:
    return StateStore(Path(settings.state_dir))


def _load_registry(
    settings: Settings, store: StateStore, explicit: Optional[Path] = None
) -> Registry:
    if explicit is not None:
        return Registry.load(explicit)
    if settings.lifecycle.registry:
        return Registry.load(Path(settings.lifecycle.registry))
    if store.registry_path.is_file():
        return Registry.load(store.registry_path)
    return Registry.load(bundled_registry_path())


def _check_choice(value: str, choices: tuple[str, ...], option: str) -> str:
    normalized = value.strip().lower()
    if normalized not in choices:
        raise UsageError(f"{option} must be one of: {', '.join(choices)} (got '{value}')")
    return normalized


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_json(payload), encoding="utf-8")
    return path


def _echo_json(payload: dict[str, Any]) -> None:
    typer.echo(render_json(payload, for_stdout=True), nl=False)


def _cell(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _table(
    headers: list[str], rows: list[list[str]], *, empty: str = "(none)", width: int = 42
) -> None:
    if not rows:
        typer.echo(empty)
        return
    truncated = [[_cell(cell, width) for cell in row] for row in rows]
    widths = [len(header) for header in headers]
    for row in truncated:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    def format_row(cells: list[str]) -> str:
        return "  ".join(cell.ljust(widths[index]) for index, cell in enumerate(cells)).rstrip()

    typer.echo(format_row(headers))
    typer.echo("  ".join("-" * width for width in widths))
    for row in truncated:
        typer.echo(format_row(row))


def _print_scan(scan: Any) -> None:
    stats = scan.stats
    typer.secho(f"ModelShift {__version__} - dependency scan", bold=True)
    typer.echo(f"Repository : {scan.repo_path}")
    typer.echo(
        f"Files      : {stats.files_scanned} scanned, {stats.files_skipped} skipped"
    )
    if scan.skipped_reasons:
        detail = ", ".join(
            f"{reason} ({count})" for reason, count in sorted(scan.skipped_reasons.items())
        )
        typer.echo(f"Skipped    : {detail}")
    typer.echo(f"Duration   : {stats.duration_ms:.1f} ms")
    typer.echo(
        f"Findings   : {stats.findings} total | {stats.confirmed} confirmed, "
        f"{stats.review_candidates} review candidate(s), {stats.unresolved} unresolved"
    )
    typer.echo()
    rows = [
        [
            finding.provider.value,
            finding.model_id or finding.value or "-",
            finding.location,
            finding.detection_type,
            finding.confidence.value,
            finding.review_state.value,
        ]
        for finding in scan.findings
    ]
    _table(
        ["PROVIDER", "MODEL / VALUE", "LOCATION", "DETECTION", "CONFIDENCE", "REVIEW"],
        rows,
        empty="No supported model references were found. This does not prove the repository has none.",
    )
    if scan.notices:
        typer.echo()
        typer.echo("Notices:")
        for notice in scan.notices[:10]:
            typer.echo(f"  - {notice}")
        if len(scan.notices) > 10:
            typer.echo(f"  ... {len(scan.notices) - 10} more")


def _print_alerts(alerts: list[Any]) -> None:
    typer.echo()
    typer.secho(f"Lifecycle warnings ({len(alerts)})", bold=True)
    rows = [
        [
            alert.severity.value,
            alert.model_id,
            alert.status.value,
            alert.shutdown_at or "unknown",
            alert.replacement_id or "-",
            alert.source_status.value,
            alert.verified_at or "never",
            str(len(alert.findings)),
        ]
        for alert in alerts
    ]
    _table(
        ["SEVERITY", "MODEL", "STATUS", "RETIREMENT", "REPLACEMENT", "SOURCE", "VERIFIED", "REFS"],
        rows,
        empty="No lifecycle warnings.",
    )
    for alert in alerts:
        if alert.severity is Severity.info:
            continue
        typer.echo()
        colour = typer.colors.RED if alert.severity is Severity.critical else typer.colors.YELLOW
        typer.secho(f"- {alert.model_id} [{alert.status.value}]", fg=colour, bold=True)
        typer.echo(f"  {alert.message}")
        if alert.source_url:
            typer.echo(f"  source: {alert.source_url}")
        if alert.excerpt:
            typer.echo(f"  excerpt: {alert.excerpt}")
        if alert.review_candidates:
            typer.echo(f"  review-only similar IDs: {', '.join(alert.review_candidates)}")


def _ci_lifecycle_failures(alerts: list[Any], settings: Settings) -> list[str]:
    reasons: list[str] = []
    critical = critical_alerts(alerts)
    if settings.ci.fail_on_critical and critical:
        names = ", ".join(alert.model_id for alert in critical[:5])
        reasons.append(f"{len(critical)} critical lifecycle finding(s): {names}")
    if settings.ci.fail_on_stale:
        stale = [alert for alert in alerts if alert.source_status is SourceStatus.stale]
        if stale:
            reasons.append(f"{len(stale)} alert(s) rely on stale evidence")
    if settings.lifecycle.fail_on_unverified:
        unverified = [
            alert
            for alert in alerts
            if alert.source_status in (SourceStatus.unverified, SourceStatus.fetch_failed)
            or alert.status is LifecycleStatus.unknown
        ]
        if unverified:
            reasons.append(f"{len(unverified)} alert(s) have no verified lifecycle source")
    return reasons


# ----------------------------------------------------------------------------- scan
@app.command("scan")
@_guard
def scan_command(
    ctx: typer.Context,
    path: Path = typer.Argument(Path("."), help="Repository directory to scan."),
    output_format: str = typer.Option(
        "table", "--format", "-f", help="Output format: table or json."
    ),
    json_out: Optional[Path] = typer.Option(
        None, "--json-out", help="Write the scan JSON payload to this file."
    ),
    include: Optional[list[str]] = typer.Option(
        None, "--include", help="Only scan files matching this glob (repeatable)."
    ),
    exclude: Optional[list[str]] = typer.Option(
        None, "--exclude", help="Additional exclude glob (repeatable)."
    ),
) -> None:
    """Detect supported model references without checking lifecycle status."""
    output_format = _check_choice(output_format, ("table", "json"), "--format")
    repo = Path(path)
    settings = _settings_for(ctx, repo)
    if include:
        settings.scan.include = list(include)
    if exclude:
        settings.scan.exclude = [*settings.scan.exclude, *exclude]

    scan = scan_repository(repo, settings)
    payload = scan_payload(scan, settings)
    with _store(settings) as store:
        store.save_scan(payload)

    if output_format == "json":
        _echo_json(payload)
    else:
        _print_scan(scan)
    if json_out:
        written = _write_json(json_out, payload)
        typer.echo(f"\nJSON written to {written}")


# ------------------------------------------------------------------------ lifecycle
@lifecycle_app.command("check")
@_guard
def lifecycle_check(
    ctx: typer.Context,
    path: Path = typer.Argument(Path("."), help="Repository directory to scan and check."),
    registry_path: Optional[Path] = typer.Option(
        None, "--registry", help="Lifecycle registry JSON to use instead of the configured one."
    ),
    output_format: str = typer.Option(
        "table", "--format", "-f", help="Output format: table or json."
    ),
    json_out: Optional[Path] = typer.Option(
        None, "--json-out", help="Write the scan + lifecycle JSON payload here."
    ),
    ci: bool = typer.Option(
        False,
        "--ci",
        help="Exit 3 when the configured CI policy is triggered by a lifecycle finding.",
    ),
    include: Optional[list[str]] = typer.Option(
        None, "--include", help="Only scan files matching this glob (repeatable)."
    ),
    exclude: Optional[list[str]] = typer.Option(
        None, "--exclude", help="Additional exclude glob (repeatable)."
    ),
) -> None:
    """Scan a repository and attach evidence-backed lifecycle warnings."""
    output_format = _check_choice(output_format, ("table", "json"), "--format")
    repo = Path(path)
    settings = _settings_for(ctx, repo)
    if include:
        settings.scan.include = list(include)
    if exclude:
        settings.scan.exclude = [*settings.scan.exclude, *exclude]

    with _store(settings) as store:
        registry = _load_registry(settings, store, registry_path)
        scan = scan_repository(repo, settings)
        alerts = evaluate_findings(scan.findings, registry, settings.lifecycle)
        finalize_stats(scan, alerts)
        payload = scan_payload(scan, settings, registry_id=registry.registry_id)
        store.save_scan(payload)

    if output_format == "json":
        _echo_json(payload)
    else:
        _print_scan(scan)
        _print_alerts(alerts)
        typer.echo()
        typer.secho("Reminder: " + DISCLAIMER, fg=typer.colors.BRIGHT_BLACK)
    if json_out:
        written = _write_json(json_out, payload)
        typer.echo(f"\nJSON written to {written}")

    if ci:
        reasons = _ci_lifecycle_failures(alerts, settings)
        if reasons:
            typer.echo()
            typer.secho("CI policy failed: " + "; ".join(reasons), fg=typer.colors.RED, err=True)
            raise typer.Exit(EXIT_LIFECYCLE)


@lifecycle_app.command("refresh")
@_guard
def lifecycle_refresh(
    ctx: typer.Context,
    registry_path: Optional[Path] = typer.Option(
        None, "--registry", help="Registry to refresh (default: configured or bundled registry)."
    ),
    out: Optional[Path] = typer.Option(
        None,
        "--out",
        help="Write the refreshed registry here (default: <state-dir>/registry.json).",
    ),
    live: bool = typer.Option(
        False,
        "--live",
        help="Allow network retrieval from the approved official hosts.",
    ),
    timeout: float = typer.Option(10.0, "--timeout", help="Per-source timeout in seconds."),
    output_format: str = typer.Option(
        "table", "--format", "-f", help="Output format: table or json."
    ),
) -> None:
    """Refresh lifecycle facts from approved sources, keeping prior facts on failure."""
    output_format = _check_choice(output_format, ("table", "json"), "--format")
    settings = _settings_for(ctx, Path.cwd())
    with _store(settings) as store:
        registry = _load_registry(settings, store, registry_path)
        outcome = refresh_registry(registry, allow_network=live, timeout=timeout)
        target = out or store.registry_path
        registry.save(target)
        store.save_registry_snapshot(registry.to_dict())

    if output_format == "json":
        payload = {
            "registry_id": registry.registry_id,
            "registry_path": str(target),
            "live": live,
            **outcome.to_dict(),
        }
        _echo_json(payload)
        return

    typer.secho(f"ModelShift {__version__} - lifecycle refresh", bold=True)
    typer.echo(f"Registry : {registry.registry_id} ({registry.path})")
    typer.echo(f"Mode     : {'live network' if live else 'saved snapshots only'}")
    typer.echo(f"Updated  : {len(outcome.updated)} record(s)")
    typer.echo(f"Unverified: {len(outcome.unverified)} record(s)")
    typer.echo(f"Failed sources: {len(outcome.failed_sources)}")
    for notice in outcome.notices:
        typer.echo(f"  - {notice}")
    typer.echo(f"Written  : {target}")


# ----------------------------------------------------------------------------- test
@app.command("test")
@_guard
def test_command(
    ctx: typer.Context,
    suite: Path = typer.Option(..., "--suite", "-s", help="Migration suite manifest (YAML or JSON)."),
    candidate: str = typer.Option(..., "--candidate", help="Candidate model ID under test."),
    incumbent: Optional[str] = typer.Option(
        None, "--incumbent", help="Incumbent model ID being migrated away from."
    ),
    outputs: Optional[Path] = typer.Option(
        None,
        "--outputs",
        help="Saved candidate responses (JSON keyed by case_id) for offline replay.",
    ),
    live: bool = typer.Option(
        False, "--live", help="Send the selected case inputs to the configured provider."
    ),
    adapter_name: str = typer.Option(
        "openai", "--adapter", help="Live adapter: openai, anthropic or gemini."
    ),
    base_url: Optional[str] = typer.Option(
        None, "--base-url", help="Override the provider base URL (e.g. a gateway)."
    ),
    max_requests: int = typer.Option(
        20, "--max-requests", min=1, help="Maximum provider requests for this run."
    ),
    timeout: float = typer.Option(30.0, "--timeout", help="Per-request timeout in seconds."),
    max_retries: int = typer.Option(
        2, "--max-retries", min=0, help="Bounded retries for timeouts and 429/5xx."
    ),
    ci: bool = typer.Option(
        False, "--ci", help="Exit 4 when failing cases exceed the configured threshold."
    ),
    output_format: str = typer.Option(
        "table", "--format", "-f", help="Output format: table or json."
    ),
    json_out: Optional[Path] = typer.Option(
        None, "--json-out", help="Write the run JSON payload here."
    ),
) -> None:
    """Compare candidate outputs against saved baselines with deterministic validators."""
    output_format = _check_choice(output_format, ("table", "json"), "--format")
    suite_path = Path(suite)
    loaded = load_suite(suite_path)
    settings = _settings_for(ctx, loaded.base_dir)

    recorded = RecordedOutputs.from_file(outputs) if outputs is not None else None
    adapter = None
    if live:
        adapter_name = _check_choice(adapter_name, tuple(sorted(ADAPTERS)), "--adapter")
        key, env_name = resolve_api_key(adapter_name)
        if not key:
            raise ConfigError(
                f"no API key found for adapter '{adapter_name}'. Set MODELSHIFT_API_KEY "
                f"or the provider-specific variable before using --live."
            )
        typer.secho(
            f"Live run: sending {len(loaded.cases)} selected test input(s) to "
            f"{adapter_name} model '{candidate}' ({env_name} configured).",
            fg=typer.colors.YELLOW,
            err=True,
        )
        adapter = build_adapter(
            adapter_name,
            api_key=key,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
        )
    elif outputs is None and not any(case.candidate_text is not None for case in loaded.cases):
        typer.secho(
            "warning: no saved candidate outputs found. Cases will be marked not comparable. "
            "Pass --outputs FILE (offline) or --live (provider run).",
            fg=typer.colors.YELLOW,
            err=True,
        )

    run = run_suite(
        loaded,
        candidate=candidate,
        incumbent=incumbent,
        mode="live" if live else "offline",
        adapter=adapter,
        recorded=recorded,
        max_requests=max_requests,
    )
    payload = run_payload(run, loaded, settings)
    with _store(settings) as store:
        store.save_run(payload)

    if output_format == "json":
        _echo_json(payload)
    else:
        _print_run(run, loaded)
    if json_out:
        written = _write_json(json_out, payload)
        typer.echo(f"\nJSON written to {written}")

    failures = run.summary.get("failed", 0) + run.summary.get("errors", 0)
    if ci and settings.ci.fail_on_regression and failures > settings.ci.max_failed_cases:
        typer.echo()
        typer.secho(
            f"CI policy failed: {failures} failing case(s), threshold "
            f"{settings.ci.max_failed_cases}.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(EXIT_REGRESSION)


def _print_run(run: Any, suite: Any) -> None:
    typer.secho(f"ModelShift {__version__} - migration test", bold=True)
    typer.echo(f"Suite     : {suite.suite_id} (hash {suite.sha256})")
    typer.echo(f"Candidate : {run.candidate_id}")
    if run.incumbent_id:
        typer.echo(f"Incumbent : {run.incumbent_id}")
    typer.echo(f"Mode      : {run.mode}" + (" (saved outputs, no provider calls)" if run.mode == "offline" else ""))
    summary = run.summary
    typer.echo(
        f"Cases     : {summary['total']} total | {summary['passed']} passed | "
        f"{summary['failed']} failed | {summary['errors']} error(s) | "
        f"{summary['not_comparable']} not comparable"
    )
    if run.request_count:
        typer.echo(f"Requests  : {run.request_count}")
    typer.echo()
    rows = []
    for case in run.cases:
        failed_checks = ", ".join(
            result.validator for result in case.validators if result.status in ("failed", "error")
        )
        rows.append(
            [
                case.case_id,
                case.status,
                case.failure_class or "-",
                failed_checks or "-",
                "yes" if case.baseline_available else "no",
            ]
        )
    _table(["CASE", "STATUS", "FAILURE", "FAILED CHECKS", "BASELINE"], rows, empty="No cases.")
    for case in run.cases:
        if case.status == "passed":
            continue
        typer.echo()
        colour = typer.colors.RED if case.status in ("failed", "error") else typer.colors.YELLOW
        typer.secho(f"- {case.case_id} [{case.status}]", fg=colour, bold=True)
        if case.message:
            typer.echo(f"  {case.message}")
        for result in case.validators:
            if result.status == "passed":
                continue
            typer.echo(f"  {result.validator} ({result.type}): {result.message}")
    typer.echo()
    for note in run.notes:
        typer.echo(f"note: {note}")
    if run.status != "passed":
        typer.secho(
            "A failing or inconclusive run is not evidence that the migration is safe.",
            fg=typer.colors.YELLOW,
        )


# --------------------------------------------------------------------------- report
@app.command("report")
@_guard
def report_command(
    ctx: typer.Context,
    run_id: Optional[str] = typer.Option(None, "--run", help="Stored run id (default: latest)."),
    scan_id: Optional[str] = typer.Option(
        None, "--scan", help="Stored scan id (default: latest)."
    ),
    out: Path = typer.Option(
        Path("modelshift-report.html"), "--out", help="HTML output path."
    ),
    json_out: Optional[Path] = typer.Option(
        None, "--json-out", help="JSON output path (default: alongside the HTML file)."
    ),
    force: bool = typer.Option(False, "--force", help="Allow overwriting existing report artifacts."),
    output_format: str = typer.Option(
        "both", "--format", "-f", help="Output format: html, json or both."
    ),
) -> None:
    """Render a self-contained HTML report and a machine-readable JSON summary."""
    output_format = _check_choice(output_format, ("html", "json", "both"), "--format")
    settings = _settings_for(ctx, Path.cwd())

    with _store(settings) as store:
        scan_record = store.get_scan(scan_id) if scan_id else store.latest_scan()
        if scan_id and scan_record is None:
            raise UsageError(f"no stored scan with id '{scan_id}'")
        run_record = store.get_run(run_id) if run_id else store.latest_run()
        if run_id and run_record is None:
            raise UsageError(f"no stored run with id '{run_id}'")
        if scan_record is None and run_record is None:
            raise UsageError(
                "nothing to report yet: run 'modelshift scan' or 'modelshift test' first"
            )

        payload = build_report_payload(
            scan_body=scan_record.body if scan_record else None,
            run_body=run_record.body if run_record else None,
            settings=settings,
        )
        if output_format == "json":
            html_path = None
            json_path = json_out or out
        elif output_format == "html":
            html_path = out
            json_path = json_out
        else:
            html_path = out
            json_path = json_out or out.with_suffix(".json")

        existing = [str(path) for path in (html_path, json_path) if path is not None and path.exists()]
        if existing and not force:
            raise UsageError("refusing to overwrite report artifact(s): " + ", ".join(existing) + "; use --force")

        artifact = write_report(payload, html_path=html_path, json_path=json_path, force=force)
        store.save_artifact(artifact)

    typer.secho(f"ModelShift {__version__} - report", bold=True)
    if artifact["html_path"]:
        typer.echo(f"HTML: {artifact['html_path']}")
    if artifact["json_path"]:
        typer.echo(f"JSON: {artifact['json_path']}")
    if scan_record is not None:
        typer.echo(f"Scan: {scan_record.id}")
    if run_record is not None:
        typer.echo(f"Run : {run_record.id}")


def main() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
