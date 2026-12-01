"""Seven read-only investigator agent tools wrapping repository, sanitizer, and ledger."""

from __future__ import annotations

import inspect
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic_ai import Agent, RunContext

from dq_investigator.repositories.base import DataReliabilityRepository
from dq_investigator.tools.evidence_ledger import EvidenceLedger
from dq_investigator.tools.sanitizer import sanitize_payload

EventCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


@dataclass
class AgentDeps:
    """Dependency container injected into every pydantic-ai tool call."""

    repo: DataReliabilityRepository
    ledger: EvidenceLedger = field(default_factory=EvidenceLedger)
    event_callback: EventCallback | None = None
    tool_call_counter: int = 0
    max_tool_calls: int = 12
    tool_trace: list[dict[str, Any]] = field(default_factory=list)


async def _emit_event(deps: AgentDeps, event: dict[str, Any]) -> None:
    if deps.event_callback is None:
        return
    maybe_awaitable = deps.event_callback(event)
    if inspect.isawaitable(maybe_awaitable):
        await maybe_awaitable


async def _begin_tool_call(
    deps: AgentDeps,
    tool_name: str,
    args: dict[str, Any],
) -> tuple[bool, float, dict[str, Any] | None]:
    """Check and increment tool budget and emit `tool_called` event."""
    if deps.tool_call_counter >= deps.max_tool_calls:
        budget_msg = (
            f"Tool call budget exhausted ({deps.tool_call_counter}/{deps.max_tool_calls}). "
            "Stop calling tools and synthesize your InvestigationReport from collected evidence."
        )
        event = {
            "event_type": "tool_returned",
            "tool_name": tool_name,
            "args": args,
            "budget_exceeded": True,
            "latency_ms": 0.0,
            "evidence_ids": [],
            "record_count": 0,
            "message": budget_msg,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        deps.tool_trace.append(event)
        await _emit_event(deps, event)
        return (
            False,
            0.0,
            {
                "status": "budget_exceeded",
                "message": budget_msg,
                "valid_evidence_ids": sorted(deps.ledger.valid_ids),
            },
        )

    deps.tool_call_counter += 1
    started_at = time.perf_counter()
    await _emit_event(
        deps,
        {
            "event_type": "tool_called",
            "tool_name": tool_name,
            "args": args,
            "call_number": deps.tool_call_counter,
            "max_tool_calls": deps.max_tool_calls,
            "timestamp": datetime.now(UTC).isoformat(),
        },
    )
    return True, started_at, None


async def _finish_tool_call(
    deps: AgentDeps,
    tool_name: str,
    args: dict[str, Any],
    started_at: float,
    evidence_ids: list[str],
    record_count: int,
) -> None:
    latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
    event = {
        "event_type": "tool_returned",
        "tool_name": tool_name,
        "args": args,
        "call_number": deps.tool_call_counter,
        "budget_exceeded": False,
        "latency_ms": latency_ms,
        "evidence_ids": evidence_ids,
        "record_count": record_count,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    deps.tool_trace.append(event)
    await _emit_event(deps, event)


async def get_incident_details(
    ctx: RunContext[AgentDeps],
    incident_id: str,
) -> dict[str, Any]:
    """Fetch full metadata, severity, affected table, job ID, and primary metric for an incident."""
    deps = ctx.deps
    tool_name = "get_incident_details"
    args = {"incident_id": incident_id}
    allowed, started_at, budget_response = await _begin_tool_call(deps, tool_name, args)
    if not allowed and budget_response is not None:
        return budget_response

    detail = deps.repo.get_incident_details(incident_id)
    if detail is None:
        await _finish_tool_call(deps, tool_name, args, started_at, [], 0)
        return {
            "found": False,
            "incident_id": incident_id,
            "message": f"Incident '{incident_id}' was not found.",
        }

    sanitized: dict[str, Any] = sanitize_payload(detail)
    ev_id = str(sanitized["evidence_id"])
    deps.ledger.record(
        evidence_id=ev_id,
        tool_name=tool_name,
        title=f"Incident {sanitized['incident_id']}: {sanitized['title']}",
        summary=(
            f"Severity={sanitized['severity']}, layer={sanitized['layer']}, "
            f"root_table={sanitized['root_table']}, blast_radius={sanitized['blast_radius_count']}"
        ),
        payload=sanitized,
    )
    deps.ledger.register_assets([detail.root_table, *detail.impacted_reports])

    await _finish_tool_call(deps, tool_name, args, started_at, [ev_id], 1)
    return {"found": True, "incident": sanitized}


async def get_failed_checks(
    ctx: RunContext[AgentDeps],
    incident_id: str,
) -> dict[str, Any]:
    """Fetch deterministic Soda, pre-ETL, anomaly, and reconciliation checks for an incident."""
    deps = ctx.deps
    tool_name = "get_failed_checks"
    args = {"incident_id": incident_id}
    allowed, started_at, budget_response = await _begin_tool_call(deps, tool_name, args)
    if not allowed and budget_response is not None:
        return budget_response

    checks = deps.repo.get_failed_checks(incident_id)
    sanitized_checks: list[dict[str, Any]] = sanitize_payload(checks)
    evidence_ids: list[str] = []
    observed_assets: list[str] = []

    for chk in sanitized_checks:
        ev_id = str(chk["evidence_id"])
        evidence_ids.append(ev_id)
        observed_assets.append(str(chk["table_name"]))
        deps.ledger.record(
            evidence_id=ev_id,
            tool_name=tool_name,
            title=f"Check {chk['check_name']} ({chk['status']})",
            summary=(
                f"[{chk['check_engine']}] {chk['table_name']}: "
                f"observed={chk['observed_value']} vs expected={chk['expected_threshold']}"
            ),
            payload=chk,
        )

    deps.ledger.register_assets(observed_assets)
    await _finish_tool_call(deps, tool_name, args, started_at, evidence_ids, len(sanitized_checks))
    return {
        "incident_id": incident_id,
        "count": len(sanitized_checks),
        "checks": sanitized_checks,
    }


async def get_metric_history(
    ctx: RunContext[AgentDeps],
    table_name: str,
    metric_name: str,
    days: int = 90,
) -> dict[str, Any]:
    """Fetch historical daily metrics, weekday median/MAD baselines, and detected anomalies."""
    deps = ctx.deps
    tool_name = "get_metric_history"
    args = {"table_name": table_name, "metric_name": metric_name, "days": days}
    allowed, started_at, budget_response = await _begin_tool_call(deps, tool_name, args)
    if not allowed and budget_response is not None:
        return budget_response

    points = deps.repo.get_metric_history(table_name=table_name, metric_name=metric_name, days=days)
    if not points:
        await _finish_tool_call(deps, tool_name, args, started_at, [], 0)
        return {
            "table_name": table_name,
            "metric_name": metric_name,
            "total_points": 0,
            "evidence_id": None,
            "message": (
                f"No historical metric data found for table '{table_name}' "
                f"and metric '{metric_name}'."
            ),
        }

    sanitized_points: list[dict[str, Any]] = sanitize_payload(points)
    first_pt = sanitized_points[0]
    canonical_table = str(first_pt.get("table_name") or table_name)
    canonical_metric = str(first_pt.get("metric_name") or metric_name)
    unit = str(first_pt.get("unit") or "")
    ev_id = str(
        first_pt.get("evidence_id")
        or f"EV-MET-{canonical_table.upper()}-{canonical_metric.upper()}"
    )

    values = [float(p["value"]) for p in sanitized_points]
    anomalies = [
        {
            "metric_date": p["metric_date"],
            "weekday": p["weekday"],
            "value": p["value"],
            "expected_median": p["expected_median"],
            "mad": p["mad"],
            "lower_bound": p["lower_bound"],
            "upper_bound": p["upper_bound"],
        }
        for p in sanitized_points
        if p["is_anomaly"]
    ]
    latest = sanitized_points[-1]
    recent_7_days = [
        {
            "metric_date": p["metric_date"],
            "weekday": p["weekday"],
            "value": p["value"],
            "expected_median": p["expected_median"],
            "mad": p["mad"],
            "is_anomaly": p["is_anomaly"],
        }
        for p in sanitized_points[-7:]
    ]

    summary_stats = {
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "mean": round(sum(values) / len(values), 4),
        "anomaly_count": len(anomalies),
    }

    ledger_payload = {
        "evidence_id": ev_id,
        "table_name": canonical_table,
        "metric_name": canonical_metric,
        "unit": unit,
        "total_points": len(sanitized_points),
        "latest_point": latest,
        "anomalies": anomalies,
        "summary_stats": summary_stats,
        "points": sanitized_points,
    }
    deps.ledger.record(
        evidence_id=ev_id,
        tool_name=tool_name,
        title=f"Metric History: {canonical_table}.{canonical_metric} ({len(sanitized_points)}d)",
        summary=(
            f"Latest ({latest['metric_date']}, {latest['weekday']}): value={latest['value']} "
            f"{unit}, expected_median={latest['expected_median']}, mad={latest['mad']}, "
            f"is_anomaly={latest['is_anomaly']} ({len(anomalies)} total anomalies in window)"
        ),
        payload=ledger_payload,
    )
    deps.ledger.register_assets([canonical_table])

    await _finish_tool_call(deps, tool_name, args, started_at, [ev_id], len(sanitized_points))
    return {
        "evidence_id": ev_id,
        "table_name": canonical_table,
        "metric_name": canonical_metric,
        "unit": unit,
        "total_points": len(sanitized_points),
        "latest_point": {
            "metric_date": latest["metric_date"],
            "weekday": latest["weekday"],
            "value": latest["value"],
            "expected_median": latest["expected_median"],
            "mad": latest["mad"],
            "lower_bound": latest["lower_bound"],
            "upper_bound": latest["upper_bound"],
            "is_anomaly": latest["is_anomaly"],
        },
        "summary_stats": summary_stats,
        "anomalies": anomalies,
        "recent_7_days": recent_7_days,
    }


async def get_airflow_logs(
    ctx: RunContext[AgentDeps],
    job_id: str,
    run_date: str,
) -> dict[str, Any]:
    """Fetch sanitized Airflow task execution log excerpts for a specific job and run date."""
    deps = ctx.deps
    tool_name = "get_airflow_logs"
    args = {"job_id": job_id, "run_date": run_date}
    allowed, started_at, budget_response = await _begin_tool_call(deps, tool_name, args)
    if not allowed and budget_response is not None:
        return budget_response

    logs = deps.repo.get_airflow_logs(job_id=job_id, run_date=run_date)
    sanitized_logs: list[dict[str, Any]] = sanitize_payload(logs)
    evidence_ids: list[str] = []

    for log in sanitized_logs:
        ev_id = str(log["evidence_id"])
        evidence_ids.append(ev_id)
        deps.ledger.record(
            evidence_id=ev_id,
            tool_name=tool_name,
            title=f"Airflow Log: {log['job_id']} (attempt {log['attempt_number']})",
            summary=(
                f"run_date={log['run_date']}, status={log['task_status']}, "
                f"error_code={log.get('error_code') or 'none'}"
            ),
            payload=log,
        )

    await _finish_tool_call(deps, tool_name, args, started_at, evidence_ids, len(sanitized_logs))
    if not sanitized_logs:
        return {
            "job_id": job_id,
            "run_date": run_date,
            "count": 0,
            "logs": [],
            "message": (
                f"No Airflow logs found for job '{job_id}' on '{run_date}'. "
                "Logs may have been purged or were never captured."
            ),
        }

    return {
        "job_id": job_id,
        "run_date": run_date,
        "count": len(sanitized_logs),
        "logs": sanitized_logs,
    }


async def get_lineage(
    ctx: RunContext[AgentDeps],
    table_name: str,
) -> dict[str, Any]:
    """Fetch upstream/downstream lineage DAG, asset statuses, and impacted business reports."""
    deps = ctx.deps
    tool_name = "get_lineage"
    args = {"table_name": table_name}
    allowed, started_at, budget_response = await _begin_tool_call(deps, tool_name, args)
    if not allowed and budget_response is not None:
        return budget_response

    graph = deps.repo.get_lineage(table_name=table_name)
    sanitized: dict[str, Any] = sanitize_payload(graph)
    ev_id = str(sanitized["evidence_id"])

    deps.ledger.record(
        evidence_id=ev_id,
        tool_name=tool_name,
        title=f"Lineage DAG: {sanitized['root_table']}",
        summary=(
            f"lineage_complete={sanitized['lineage_complete']}, "
            f"nodes={len(sanitized['nodes'])}, edges={len(sanitized['edges'])}, "
            f"impacted_reports={len(sanitized['impacted_reports'])}"
        ),
        payload=sanitized,
    )
    # Register only real asset names returned by the lineage registry.
    deps.ledger.register_assets(node.name for node in graph.nodes)

    await _finish_tool_call(deps, tool_name, args, started_at, [ev_id], len(graph.nodes))
    return sanitized


async def get_business_rules(
    ctx: RunContext[AgentDeps],
    table_name: str,
) -> dict[str, Any]:
    """Fetch table owner, SLA target, criticality, tolerance policies, and escalation channel."""
    deps = ctx.deps
    tool_name = "get_business_rules"
    args = {"table_name": table_name}
    allowed, started_at, budget_response = await _begin_tool_call(deps, tool_name, args)
    if not allowed and budget_response is not None:
        return budget_response

    rules = deps.repo.get_business_rules(table_name=table_name)
    sanitized_rules: list[dict[str, Any]] = sanitize_payload(rules)
    evidence_ids: list[str] = []
    observed_assets: list[str] = []

    for rule in sanitized_rules:
        ev_id = str(rule["evidence_id"])
        evidence_ids.append(ev_id)
        observed_assets.append(str(rule["table_name"]))
        deps.ledger.record(
            evidence_id=ev_id,
            tool_name=tool_name,
            title=f"Business Rule {rule['rule_id']} ({rule['rule_type']})",
            summary=(
                f"{rule['table_name']} owned by {rule['owner']} "
                f"(criticality={rule['criticality']}, sla={rule.get('sla_time_eet') or 'none'})"
            ),
            payload=rule,
        )

    deps.ledger.register_assets(observed_assets)
    await _finish_tool_call(deps, tool_name, args, started_at, evidence_ids, len(sanitized_rules))
    return {
        "table_name": table_name,
        "count": len(sanitized_rules),
        "rules": sanitized_rules,
    }


async def get_similar_past_incidents(
    ctx: RunContext[AgentDeps],
    error_signature: str,
    table_name: str,
) -> dict[str, Any]:
    """Search resolved historical incidents matching an error signature and/or table name."""
    deps = ctx.deps
    tool_name = "get_similar_past_incidents"
    args = {"error_signature": error_signature, "table_name": table_name}
    allowed, started_at, budget_response = await _begin_tool_call(deps, tool_name, args)
    if not allowed and budget_response is not None:
        return budget_response

    matches = deps.repo.get_similar_past_incidents(
        error_signature=error_signature,
        table_name=table_name,
    )
    sanitized_matches: list[dict[str, Any]] = sanitize_payload(matches)
    evidence_ids: list[str] = []

    for item in sanitized_matches:
        ev_id = str(item["evidence_id"])
        evidence_ids.append(ev_id)
        deps.ledger.record(
            evidence_id=ev_id,
            tool_name=tool_name,
            title=f"Historical Incident {item['historical_incident_id']} ({item['table_name']})",
            summary=(
                f"Resolved {item['resolved_at']} (score={item.get('similarity_score')}): "
                f"{item['root_cause']}"
            ),
            payload=item,
        )

    await _finish_tool_call(
        deps, tool_name, args, started_at, evidence_ids, len(sanitized_matches)
    )
    return {
        "error_signature": error_signature,
        "table_name": table_name,
        "count": len(sanitized_matches),
        "matches": sanitized_matches,
    }


INVESTIGATOR_TOOLS = (
    get_incident_details,
    get_failed_checks,
    get_metric_history,
    get_airflow_logs,
    get_lineage,
    get_business_rules,
    get_similar_past_incidents,
)


def register_investigator_tools(agent: Agent[AgentDeps, Any]) -> None:
    """Register all 7 read-only investigator tools on a pydantic-ai Agent instance."""
    for tool_fn in INVESTIGATOR_TOOLS:
        agent.tool(tool_fn)
