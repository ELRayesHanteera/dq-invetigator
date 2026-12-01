"""Command-line interface for listing incidents and running verified AI investigations."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Annotated, Any, Literal, cast

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from dq_investigator.agent.model_factory import build_model
from dq_investigator.agent.runner import InvestigationRunner, InvestigationRunResult
from dq_investigator.config import LLMProvider, Settings
from dq_investigator.repositories.base import DataReliabilityRepository
from dq_investigator.repositories.doris_repo import DorisRepository
from dq_investigator.repositories.mock_repo import MockRepository

app = typer.Typer(
    name="dq-investigator",
    help="Evidence-verified AI Incident Investigator for Data Reliability pipelines.",
    no_args_is_help=True,
)

_SEVERITY_STYLES: dict[str, str] = {
    "critical": "bold red",
    "high": "bold yellow",
    "medium": "cyan",
    "low": "dim",
}

_RISK_STYLES: dict[str, str] = {
    "high": "bold red",
    "medium": "yellow",
    "low": "green",
}

_CONFIDENCE_STYLES: dict[str, str] = {
    "high": "bold green",
    "medium": "yellow",
    "low": "dim",
}

_VALID_PROVIDERS: set[str] = {"gemini_api", "vertex_enterprise", "openai_compatible"}


def build_repository(settings: Settings) -> DataReliabilityRepository:
    """Instantiate the configured read-only repository backend (Mock or Apache Doris)."""
    if settings.data_backend == "doris":
        return DorisRepository(settings)
    return MockRepository(settings.resolved_fixtures_dir)


def _render_live_event(console: Console, event: dict[str, Any]) -> None:
    """Print live investigation tool trace and verification events as they occur."""
    event_type = str(event.get("event_type", ""))

    if event_type == "investigation_started":
        console.print(
            f"[bold cyan]>> Investigation started[/bold cyan] "
            f"run=[bold]{event.get('run_id')}[/bold] "
            f"incident=[bold]{event.get('incident_id')}[/bold] "
            f"model=[cyan]{event.get('model_name')}[/cyan] "
            f"provider=[dim]{event.get('provider')}[/dim]"
        )
    elif event_type == "tool_called":
        call_num = event.get("call_number", "?")
        max_calls = event.get("max_tool_calls", "?")
        tool_name = event.get("tool_name", "")
        args = event.get("args", {})
        args_str = ", ".join(f"{k}={v!r}" for k, v in args.items())
        console.print(
            f"  [dim][{call_num}/{max_calls}][/dim] "
            f"[cyan]CALL[/cyan] [bold]{tool_name}[/bold]({args_str})"
        )
    elif event_type == "tool_returned":
        tool_name = event.get("tool_name", "")
        if event.get("budget_exceeded"):
            console.print(f"       [bold yellow]BUDGET EXCEEDED[/bold yellow] on {tool_name}")
            return
        latency = event.get("latency_ms", 0.0)
        ev_ids = event.get("evidence_ids") or []
        rec_count = event.get("record_count", 0)
        ev_preview = ", ".join(ev_ids[:4])
        if len(ev_ids) > 4:
            ev_preview += f", +{len(ev_ids) - 4} more"
        ev_suffix = (
            f" evidence=[green]{ev_preview}[/green]"
            if ev_preview
            else " evidence=[dim]none[/dim]"
        )
        console.print(
            f"       [green]OK[/green] {tool_name} "
            f"records={rec_count} latency={latency:.1f}ms{ev_suffix}"
        )
    elif event_type == "verification_checked":
        attempt = event.get("attempt", 0)
        is_valid = bool(event.get("is_valid"))
        cited = len(event.get("cited_ids") or [])
        if is_valid:
            console.print(
                f"  [bold green]VERIFY PASS[/bold green] (attempt {attempt}) "
                f"— {cited} grounded EV-* citation(s), 0 hallucinations"
            )
        else:
            issue_count = event.get("issue_count", 0)
            console.print(
                f"  [bold red]VERIFY FAIL[/bold red] (attempt {attempt}) "
                f"— {issue_count} violation(s) detected"
            )
    elif event_type == "verification_failed_retrying":
        retry_num = event.get("retry_number", "?")
        max_retries = event.get("max_retries", "?")
        console.print(
            f"  [bold yellow]RETRYING[/bold yellow] "
            f"self-correction attempt {retry_num}/{max_retries}..."
        )
    elif event_type == "investigation_failed":
        console.print(
            f"  [bold red]FAILED[/bold red] "
            f"{event.get('error_type')}: {event.get('error_message')}"
        )


def render_investigation_result(console: Console, result: InvestigationRunResult) -> None:
    """Render a structured Rich executive report for an InvestigationRunResult."""
    report = result.report
    verification = result.verification

    # 1. Header & Verification Status Panel
    is_verified = result.verification_status == "verified"
    badge_text = (
        "[bold green][VERIFIED][/bold green] 100% of cited EV-* IDs and assets grounded"
        if is_verified
        else (
            f"[bold red][QUARANTINED][/bold red] Draft failed verification after "
            f"{result.retry_count} retry attempt(s); safe fallback emitted"
        )
    )
    status_badge = (
        "[bold green]RESOLVED HYPOTHESIS[/bold green]"
        if report.status == "resolved_hypothesis"
        else "[bold yellow]INSUFFICIENT EVIDENCE (ABSTAINED)[/bold yellow]"
    )

    header_lines = [
        f"[bold]Incident:[/bold] {result.incident_id}   [bold]Run ID:[/bold] {result.run_id}",
        f"[bold]Report Status:[/bold] {status_badge}",
        f"[bold]Verification Gate:[/bold] {badge_text}",
        (
            f"[bold]Telemetry:[/bold] model={result.model_name} | provider={result.provider} | "
            f"tools={result.tool_calls_count} | retries={result.retry_count} | "
            f"tokens={result.input_tokens}in/{result.output_tokens}out | "
            f"cost=${result.estimated_cost_usd:.5f} | latency={result.latency_ms:.0f}ms"
        ),
        "",
        f"[bold]Executive Summary:[/bold]\n{escape(report.summary)}",
    ]
    console.print()
    console.print(
        Panel(
            "\n".join(header_lines),
            title="AI Incident Investigation Report",
            border_style="green" if is_verified else "red",
        )
    )

    # 2. Confirmed Facts Panel
    if report.confirmed_facts:
        fact_lines = [
            f"- {escape(fact.statement)}  "
            f"[bold cyan]{escape(', '.join(fact.evidence_ids))}[/bold cyan]"
            for fact in report.confirmed_facts
        ]
        facts_body = "\n".join(fact_lines)
    else:
        facts_body = "[dim]No confirmed facts recorded.[/dim]"

    console.print(
        Panel(
            facts_body,
            title=f"Confirmed Facts ({len(report.confirmed_facts)})",
            border_style="green",
        )
    )

    # 3. Probable Causes Panel
    if report.probable_causes:
        cause_lines: list[str] = []
        for cause in report.probable_causes:
            conf_style = _CONFIDENCE_STYLES.get(cause.confidence, "white")
            spec_tag = (
                " [bold yellow]\\[SPECULATIVE][/bold yellow]" if cause.is_speculative else ""
            )
            ev_tag = (
                f"  [bold cyan]{escape(', '.join(cause.supporting_evidence_ids))}[/bold cyan]"
                if cause.supporting_evidence_ids
                else "  [dim](no supporting EV-* IDs)[/dim]"
            )
            cause_lines.append(
                f"- [{conf_style}]\\[{cause.confidence.upper()}][/{conf_style}]{spec_tag} "
                f"{escape(cause.hypothesis)}{ev_tag}"
            )
        causes_body = "\n".join(cause_lines)
    else:
        causes_body = "[dim]No probable causes asserted (abstained).[/dim]"

    console.print(
        Panel(
            causes_body,
            title=f"Probable Causes ({len(report.probable_causes)})",
            border_style="cyan" if report.status == "resolved_hypothesis" else "yellow",
        )
    )

    # 4. Impacted Assets & Missing Information
    assets_text = (
        ", ".join(f"[bold]{escape(asset)}[/bold]" for asset in report.impacted_assets)
        if report.impacted_assets
        else "[dim]None verified for this report[/dim]"
    )
    console.print(
        Panel(
            assets_text,
            title=f"Verified Impacted Assets ({len(report.impacted_assets)})",
            border_style="blue",
        )
    )

    if report.missing_information:
        missing_lines = "\n".join(f"- {escape(item)}" for item in report.missing_information)
        console.print(
            Panel(
                missing_lines,
                title="Missing Context Needed to Confirm",
                border_style="yellow",
            )
        )

    # 5. Recommended Next Steps Panel (readable across narrow and wide terminals)
    if report.recommended_next_steps:
        action_blocks: list[str] = []
        for action in report.recommended_next_steps:
            risk_style = _RISK_STYLES.get(action.risk_level, "white")
            gate_label = (
                "[bold yellow]HUMAN APPROVAL REQUIRED[/bold yellow]"
                if action.requires_human_approval
                else "[bold red]BLOCKED[/bold red]"
            )
            precond_lines = (
                "\n".join(f"    * {p}" for p in action.preconditions)
                if action.preconditions
                else "    * (none)"
            )
            action_blocks.append(
                f"[bold cyan]{escape(action.action_id)}[/bold cyan] "
                f"[magenta]\\[{escape(action.action_type)}][/magenta] "
                f"[{risk_style}]\\[RISK: {escape(action.risk_level.upper())}][/{risk_style}] "
                f"{gate_label}\n"
                f"  [bold]{escape(action.title)}[/bold]\n"
                f"  [dim]Target Asset:[/dim] {escape(action.target_asset)}\n"
                f"  [dim]Preconditions:[/dim]\n{escape(precond_lines)}\n"
                f"  [dim]Post-Action Validation:[/dim] {escape(action.post_action_validation)}"
            )
        console.print(
            Panel(
                "\n\n".join(action_blocks),
                title=(
                    f"Recommended Next Steps ({len(report.recommended_next_steps)}) "
                    "— Human-in-the-Loop Gate"
                ),
                border_style="magenta",
            )
        )

    # 6. Quarantine Diagnostics (only when quarantined)
    if not is_verified and verification.issues:
        diag_lines = [
            escape(
                f"- [{issue.code}] {issue.message}"
                + (f" (offending={issue.offending_value!r})" if issue.offending_value else "")
            )
            for issue in verification.issues
        ]
        console.print(
            Panel(
                "\n".join(diag_lines),
                title="Quarantine Audit Diagnostics (Rejected Draft Issues)",
                border_style="red",
            )
        )


@app.command("list")
def list_incidents_cmd(
    status: Annotated[
        str | None,
        typer.Option("--status", "-s", help="Filter incidents by status (e.g., open, resolved)."),
    ] = None,
) -> None:
    """List data quality incidents from the configured read-only backend."""
    console = Console()
    settings = Settings()
    repo = build_repository(settings)
    incidents = repo.list_incidents(status=status)

    table = Table(
        title=(
            f"Data Quality Incident Queue "
            f"(backend={settings.data_backend.upper()}, model={settings.llm_model})"
        ),
        show_lines=False,
    )
    table.add_column("Incident ID", style="bold cyan", no_wrap=True)
    table.add_column("Severity", no_wrap=True)
    table.add_column("Layer", style="magenta", no_wrap=True)
    table.add_column("Root Table", style="bold", overflow="fold")
    table.add_column("Blast", justify="right", no_wrap=True)
    table.add_column("Title", overflow="fold")

    for inc in incidents:
        sev_style = _SEVERITY_STYLES.get(inc.severity, "white")
        table.add_row(
            inc.incident_id,
            Text(inc.severity.upper(), style=sev_style),
            inc.layer,
            inc.root_table,
            str(inc.blast_radius_count),
            inc.title,
        )

    console.print(table)
    console.print(f"[dim]Showing {len(incidents)} incident(s).[/dim]")


@app.command("investigate")
def investigate_cmd(
    incident_id: Annotated[
        str,
        typer.Argument(help="Incident ID to investigate (e.g., INC-2026-001)."),
    ],
    model: Annotated[
        str | None,
        typer.Option("--model", "-m", help="Override configured LLM model ID."),
    ] = None,
    provider: Annotated[
        str | None,
        typer.Option(
            "--provider",
            "-p",
            help="Override LLM provider (gemini_api, vertex_enterprise, openai_compatible).",
        ),
    ] = None,
    max_tool_calls: Annotated[
        int | None,
        typer.Option(
            "--max-tool-calls",
            min=1,
            max=100,
            help="Override per-run tool call budget.",
        ),
    ] = None,
    max_retries: Annotated[
        int | None,
        typer.Option(
            "--max-retries",
            min=0,
            max=10,
            help="Override verifier self-correction retry limit.",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print the complete InvestigationRunResult as JSON."),
    ] = False,
) -> None:
    """Run an evidence-verified AI investigation for a single incident."""
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    console = Console(stderr=json_output)
    settings = Settings()

    if provider is not None and provider not in _VALID_PROVIDERS:
        console.print(
            f"[bold red]Invalid provider {provider!r}.[/bold red] "
            f"Choose one of: {', '.join(sorted(_VALID_PROVIDERS))}."
        )
        raise typer.Exit(code=2)

    overrides: dict[str, Any] = {}
    if max_tool_calls is not None:
        overrides["max_tool_calls"] = max_tool_calls
    if max_retries is not None:
        overrides["max_verification_retries"] = max_retries
    if overrides:
        settings = settings.model_copy(update=overrides)

    repo = build_repository(settings)
    detail = repo.get_incident_details(incident_id)
    if detail is None:
        console.print(f"[bold red]Incident '{incident_id}' not found.[/bold red]")
        raise typer.Exit(code=1)

    selected_provider: LLMProvider | None = (
        cast(Literal["gemini_api", "vertex_enterprise", "openai_compatible"], provider)
        if provider is not None
        else None
    )

    try:
        llm_model = build_model(settings, model_name=model, provider=selected_provider)
    except Exception as exc:
        console.print(f"[bold red]Failed to initialize LLM model:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    runner = InvestigationRunner(
        repo=repo,
        model=llm_model,
        settings=settings,
        provider_name=selected_provider or settings.llm_provider,
    )

    def _on_event(event: dict[str, Any]) -> None:
        if not json_output:
            _render_live_event(console, event)

    try:
        result = asyncio.run(runner.run(detail.incident_id, on_event=_on_event))
    except Exception as exc:
        console.print(f"[bold red]Investigation failed:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(result.model_dump(mode="json"), indent=2))
    else:
        render_investigation_result(console, result)


if __name__ == "__main__":
    app()
