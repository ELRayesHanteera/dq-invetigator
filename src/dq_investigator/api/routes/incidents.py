"""Incident queue and telemetry detail API routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from dq_investigator.api.deps import RepoDep, StoreDep
from dq_investigator.api.schemas import IncidentDetailResponse, IncidentQueueItem

router = APIRouter(prefix="/api/incidents", tags=["incidents"])


@router.get("", response_model=list[IncidentQueueItem])
def list_incidents(
    repo: RepoDep,
    store: StoreDep,
    status: Annotated[
        str | None,
        Query(description="Optional incident status filter (e.g., open, resolved)."),
    ] = None,
    severity: Annotated[
        str | None,
        Query(description="Optional severity filter (critical, high, medium, low)."),
    ] = None,
    layer: Annotated[
        str | None,
        Query(description="Optional pipeline layer filter (SOURCE, STAGING, ODS, DDS, REPORT)."),
    ] = None,
) -> list[IncidentQueueItem]:
    """List incidents enriched with their latest AI investigation status and run ID."""
    incidents = repo.list_incidents(status=status)

    severity_filter = (
        severity.strip().lower() if severity is not None and severity.strip() else None
    )
    layer_filter = layer.strip().upper() if layer is not None and layer.strip() else None

    if severity_filter is not None:
        incidents = [inc for inc in incidents if inc.severity.lower() == severity_filter]
    if layer_filter is not None:
        incidents = [inc for inc in incidents if inc.layer.upper() == layer_filter]

    latest_by_incident = store.get_latest_runs_by_incident(
        [inc.incident_id for inc in incidents]
    )

    enriched: list[IncidentQueueItem] = []
    for inc in incidents:
        latest = latest_by_incident.get(inc.incident_id)
        enriched.append(
            IncidentQueueItem(
                **inc.model_dump(),
                latest_run_id=latest.run_id if latest is not None else None,
                latest_investigation_status=latest.status if latest is not None else None,
                latest_report_status=latest.report_status if latest is not None else None,
                latest_run_at=latest.created_at if latest is not None else None,
            )
        )
    return enriched


@router.get("/{incident_id}", response_model=IncidentDetailResponse)
def get_incident_detail(
    incident_id: str,
    repo: RepoDep,
    store: StoreDep,
) -> IncidentDetailResponse:
    """Return full incident details, failed checks, lineage DAG, 90-day metrics, and latest run."""
    detail = repo.get_incident_details(incident_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Incident '{incident_id}' not found.",
        )

    failed_checks = repo.get_failed_checks(detail.incident_id)
    lineage = repo.get_lineage(detail.root_table)
    metric_history = repo.get_metric_history(
        table_name=detail.root_table,
        metric_name=detail.primary_metric,
        days=90,
    )
    business_rules = repo.get_business_rules(detail.root_table)
    latest_run = store.get_latest_runs_by_incident([detail.incident_id]).get(detail.incident_id)

    return IncidentDetailResponse(
        incident=detail,
        failed_checks=failed_checks,
        lineage=lineage,
        metric_history=metric_history,
        business_rules=business_rules,
        latest_run=latest_run,
    )
