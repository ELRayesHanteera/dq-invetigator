"""Read-only repository protocol and typed domain DTOs for DQ telemetry."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

PipelineLayer = Literal["SOURCE", "STAGING", "ODS", "DDS", "REPORT"]
AssetStatus = Literal["healthy", "degraded", "failed"]
IncidentSeverity = Literal["critical", "high", "medium", "low"]


class IncidentSummary(BaseModel):
    """Compact incident metadata for queue listings and overview screens."""

    evidence_id: str
    incident_id: str
    title: str
    severity: IncidentSeverity
    status: str
    layer: PipelineLayer
    root_table: str
    business_domain: str
    detected_at: datetime
    run_date: str
    blast_radius_count: int = 0
    impacted_reports: list[str] = Field(default_factory=list)


class IncidentDetail(IncidentSummary):
    """Full incident record including failure signature, job ID, and primary metric."""

    description: str
    job_id: str
    primary_metric: str
    error_signature: str


class FailedCheckRecord(BaseModel):
    """Deterministic DQ check execution record associated with an incident."""

    evidence_id: str
    check_id: str
    incident_id: str
    table_name: str
    check_name: str
    check_engine: str
    status: str
    severity: str
    observed_value: str
    expected_threshold: str
    executed_at: datetime
    details: str


class MetricPoint(BaseModel):
    """Single daily metric observation with weekday median/MAD anomaly bounds."""

    evidence_id: str | None = None
    table_name: str = ""
    metric_name: str = ""
    unit: str = ""
    metric_date: str
    weekday: str
    value: float
    expected_median: float
    mad: float
    lower_bound: float
    upper_bound: float
    is_anomaly: bool


class AirflowLogExcerpt(BaseModel):
    """Sanitized Airflow task log excerpt for a pipeline execution attempt."""

    evidence_id: str
    job_id: str
    incident_id: str | None = None
    run_date: str
    task_status: str
    attempt_number: int = 1
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_sec: float | None = None
    error_code: str | None = None
    log_excerpt: str


class LineageNode(BaseModel):
    """Asset node in the SOURCE -> STAGING -> ODS -> DDS -> REPORT lineage DAG."""

    id: str
    name: str
    layer: PipelineLayer
    status: AssetStatus
    owner: str = ""
    criticality: str = "medium"
    domain: str = ""
    lineage_complete: bool = True


class LineageEdge(BaseModel):
    """Directed data-flow edge between two assets produced by an ETL/BI job."""

    source: str
    target: str
    job_name: str


class LineageGraph(BaseModel):
    """Subgraph of upstream, downstream, and sibling pipeline assets for a table."""

    evidence_id: str
    root_table: str
    lineage_complete: bool = True
    nodes: list[LineageNode] = Field(default_factory=list)
    edges: list[LineageEdge] = Field(default_factory=list)
    upstream_tables: list[str] = Field(default_factory=list)
    downstream_tables: list[str] = Field(default_factory=list)
    impacted_reports: list[str] = Field(default_factory=list)


class BusinessRule(BaseModel):
    """Governance metadata, SLA, tolerance policy, and ownership for a table."""

    evidence_id: str
    rule_id: str
    table_name: str
    owner: str
    domain: str
    sla_time_eet: str | None = None
    criticality: str
    rule_type: str
    tolerance_description: str
    escalation_channel: str


class HistoricalIncident(BaseModel):
    """Past resolved incident and verified fix retrieved for similarity matching."""

    evidence_id: str
    historical_incident_id: str
    table_name: str
    related_tables: list[str] = Field(default_factory=list)
    error_signature: str
    resolved_at: str
    root_cause: str
    verified_fix: str
    resolution_time_minutes: int | None = None
    prevention_action: str | None = None
    similarity_score: float | None = None


@runtime_checkable
class DataReliabilityRepository(Protocol):
    """Strict read-only interface for querying deterministic DQ platform data."""

    def list_incidents(self, status: str | None = None) -> list[IncidentSummary]:
        """List incidents, optionally filtered by status (case-insensitive)."""
        ...

    def get_incident_details(self, incident_id: str) -> IncidentDetail | None:
        """Fetch full incident metadata for a single incident ID, or None if missing."""
        ...

    def get_failed_checks(self, incident_id: str) -> list[FailedCheckRecord]:
        """Fetch deterministic DQ checks recorded for an incident."""
        ...

    def get_metric_history(
        self,
        table_name: str,
        metric_name: str,
        days: int = 90,
    ) -> list[MetricPoint]:
        """Fetch daily historical metric points and MAD baselines for a table metric."""
        ...

    def get_airflow_logs(
        self,
        job_id: str,
        run_date: str,
    ) -> list[AirflowLogExcerpt]:
        """Fetch sanitized Airflow task execution log excerpts for a job and run date."""
        ...

    def get_lineage(self, table_name: str) -> LineageGraph:
        """Fetch upstream/downstream lineage DAG and blast radius for a table."""
        ...

    def get_business_rules(self, table_name: str) -> list[BusinessRule]:
        """Fetch table ownership, SLAs, and data quality tolerance rules."""
        ...

    def get_similar_past_incidents(
        self,
        error_signature: str,
        table_name: str,
    ) -> list[HistoricalIncident]:
        """Search historical resolved incidents matching an error signature and/or table."""
        ...
