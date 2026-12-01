"""Executive KPI analytics, governance audit log, and model benchmark routes."""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Query

from dq_investigator.api.deps import RepoDep, SettingsDep, StoreDep
from dq_investigator.api.schemas import AnalyticsKPIs, AuditLogPage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/kpis", response_model=AnalyticsKPIs)
def get_analytics_kpis(
    repo: RepoDep,
    store: StoreDep,
) -> AnalyticsKPIs:
    """Return executive reliability, groundedness, acceptance rate, latency, and safety KPIs."""
    incidents = repo.list_incidents()
    return store.compute_kpis(incidents)


@router.get("/audit", response_model=AuditLogPage)
def get_audit_log(
    store: StoreDep,
    incident_id: Annotated[str | None, Query(description="Filter by incident ID.")] = None,
    status: Annotated[
        str | None,
        Query(description="Filter by run status (running, completed, quarantined, failed)."),
    ] = None,
    model_name: Annotated[str | None, Query(description="Filter by LLM model name.")] = None,
    verdict: Annotated[
        str | None,
        Query(description="Filter by latest engineer verdict."),
    ] = None,
    search: Annotated[
        str | None,
        Query(description="Case-insensitive substring search across run/incident/model/status."),
    ] = None,
    page: Annotated[int, Query(ge=1, description="1-indexed page number.")] = 1,
    page_size: Annotated[
        int, Query(ge=1, le=100, description="Number of audit entries per page.")
    ] = 20,
) -> AuditLogPage:
    """Return a paginated, filterable governance audit log across all investigation runs."""
    return store.list_audit_runs(
        incident_id=incident_id,
        status=status,
        model_name=model_name,
        verdict=verdict,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/benchmarks", response_model=list[dict[str, Any]])
def get_benchmark_results(
    settings: SettingsDep,
) -> list[dict[str, Any]]:
    """Read `data/benchmark_results.json` and return model comparison rows ([] if absent)."""
    path = settings.resolved_benchmark_results_path
    if not path.exists():
        return []

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read benchmark results from %s: %s", path, exc)
        return []

    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        nested = raw.get("results")
        if isinstance(nested, list):
            return [item for item in nested if isinstance(item, dict)]
    return []
