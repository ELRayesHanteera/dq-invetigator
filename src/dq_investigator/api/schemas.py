"""FastAPI request and response schemas for the Reliability Command Center API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from dq_investigator.config import DataBackend, LLMProvider
from dq_investigator.repositories.base import (
    BusinessRule,
    FailedCheckRecord,
    IncidentDetail,
    IncidentSummary,
    LineageGraph,
    MetricPoint,
)
from dq_investigator.schemas import InvestigationStatus
from dq_investigator.storage.store import (
    AnalyticsKPIs,
    AuditLogPage,
    AuditRunSummary,
    EngineerFeedbackRecord,
    EvidenceSnapshotRecord,
    InvestigationRunDetail,
    LatestRunSummary,
    RemediationApprovalRecord,
    RunStatus,
)


class HealthResponse(BaseModel):
    """System status payload consumed by health probes and the Command Center status pill."""

    status: Literal["ok"] = "ok"
    data_backend: DataBackend
    llm_provider: LLMProvider
    llm_model: str
    prompt_version: str
    available_models: list[str]
    database_ok: bool
    timestamp: datetime


class IncidentQueueItem(IncidentSummary):
    """Incident queue entry enriched with latest AI investigation run metadata."""

    latest_run_id: str | None = None
    latest_investigation_status: RunStatus | None = None
    latest_report_status: InvestigationStatus | None = None
    latest_run_at: datetime | None = None


class IncidentDetailResponse(BaseModel):
    """Complete incident telemetry bundle for the Investigation Workspace screen."""

    incident: IncidentDetail
    failed_checks: list[FailedCheckRecord] = Field(default_factory=list)
    lineage: LineageGraph
    metric_history: list[MetricPoint] = Field(default_factory=list)
    business_rules: list[BusinessRule] = Field(default_factory=list)
    latest_run: LatestRunSummary | None = None


class StartInvestigationRequest(BaseModel):
    """Optional overrides when launching an AI investigation for an incident."""

    model_name: str | None = None
    provider: LLMProvider | None = None


class StartInvestigationResponse(BaseModel):
    """Immediate response returned when an asynchronous investigation task is queued."""

    run_id: str
    incident_id: str
    status: Literal["running"] = "running"
    model_name: str
    provider: str


__all__ = [
    "AnalyticsKPIs",
    "AuditLogPage",
    "AuditRunSummary",
    "EngineerFeedbackRecord",
    "EvidenceSnapshotRecord",
    "HealthResponse",
    "IncidentDetailResponse",
    "IncidentQueueItem",
    "InvestigationRunDetail",
    "LatestRunSummary",
    "RemediationApprovalRecord",
    "StartInvestigationRequest",
    "StartInvestigationResponse",
]
