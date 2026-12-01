"""Operational audit store for persisting runs, evidence, feedback, approvals, and KPIs."""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, Field
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from dq_investigator.agent.runner import InvestigationRunResult, VerificationStatus
from dq_investigator.repositories.base import IncidentSummary
from dq_investigator.schemas import (
    EngineerFeedback,
    FeedbackVerdict,
    InvestigationReport,
    InvestigationStatus,
    PostValidationStatus,
    RemediationDecision,
    VerificationResult,
)
from dq_investigator.storage.database import create_session_factory, init_db
from dq_investigator.storage.models import (
    EngineerFeedbackORM,
    EvidenceSnapshotORM,
    InvestigationRunORM,
    RemediationApprovalORM,
)

RunStatus = Literal["running", "completed", "quarantined", "failed"]
ApprovalState = Literal["pending", "approved", "rejected"]

_ACCEPTED_VERDICTS: frozenset[str] = frozenset({"accurate", "partially_accurate"})
_ACTIVE_INCIDENT_CLOSED_STATUSES: frozenset[str] = frozenset({"resolved", "closed"})


class RunNotFoundError(LookupError):
    """Raised when a requested investigation run_id does not exist."""


class ActionNotFoundError(LookupError):
    """Raised when a requested action_id does not belong to an investigation run."""


class EvidenceSnapshotRecord(BaseModel):
    """Serialized evidence snapshot stored in `evidence_snapshots`."""

    evidence_id: str
    tool_name: str
    title: str
    summary: str
    payload: dict[str, Any]
    captured_at: datetime


class EngineerFeedbackRecord(BaseModel):
    """Persisted human engineer feedback record."""

    id: int
    run_id: str
    reviewer_name: str
    verdict: FeedbackVerdict
    corrected_root_cause: str | None = None
    notes: str | None = None
    created_at: datetime


class RemediationApprovalRecord(BaseModel):
    """Persisted human-in-the-loop remediation decision (strictly log-only, never auto-executed)."""

    id: int
    run_id: str
    action_id: str
    action_title: str
    decision: ApprovalState
    approver_name: str | None = None
    comment: str | None = None
    post_validation_status: PostValidationStatus = "pending"
    decided_at: datetime | None = None
    executed: bool = False


class LatestRunSummary(BaseModel):
    """Compact summary of the most recent investigation run for an incident."""

    run_id: str
    incident_id: str
    status: RunStatus
    verification_status: VerificationStatus | None = None
    report_status: InvestigationStatus | None = None
    model_name: str
    provider: str
    retry_count: int = 0
    latency_ms: float = 0.0
    created_at: datetime
    completed_at: datetime | None = None


class InvestigationRunDetail(BaseModel):
    """Complete investigation run audit record with evidence map, feedback, and approvals."""

    run_id: str
    incident_id: str
    status: RunStatus
    verification_status: VerificationStatus | None = None
    first_pass_valid: bool | None = None
    model_name: str
    provider: str
    prompt_version: str
    report: InvestigationReport | None = None
    verification: VerificationResult | None = None
    quarantined_draft: dict[str, Any] | None = None
    quarantine_reason: str | None = None
    error_message: str | None = None
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    evidence_map: dict[str, EvidenceSnapshotRecord] = Field(default_factory=dict)
    feedback: list[EngineerFeedbackRecord] = Field(default_factory=list)
    approvals: list[RemediationApprovalRecord] = Field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    retry_count: int = 0
    created_at: datetime
    completed_at: datetime | None = None


class AuditRunSummary(BaseModel):
    """Row representation for the Governance & Audit Log table."""

    run_id: str
    incident_id: str
    status: RunStatus
    verification_status: VerificationStatus | None = None
    report_status: InvestigationStatus | None = None
    first_pass_valid: bool | None = None
    model_name: str
    provider: str
    prompt_version: str
    retry_count: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    latency_ms: float
    latest_verdict: FeedbackVerdict | None = None
    feedback_count: int = 0
    approved_actions_count: int = 0
    rejected_actions_count: int = 0
    pending_actions_count: int = 0
    created_at: datetime
    completed_at: datetime | None = None


class AuditLogPage(BaseModel):
    """Paginated response for `GET /api/analytics/audit`."""

    items: list[AuditRunSummary]
    total: int
    page: int
    page_size: int
    total_pages: int


class AnalyticsKPIs(BaseModel):
    """Executive reliability & governance KPIs for `GET /api/analytics/kpis`."""

    active_incidents: int
    total_incidents: int
    active_incidents_by_severity: dict[str, int]
    impacted_reports_count: int
    impacted_reports: list[str]
    total_runs: int
    completed_runs: int
    quarantined_runs: int
    failed_runs: int
    running_runs: int
    verifier_groundedness_pct: float | None
    first_pass_groundedness_pct: float | None
    hallucination_catches_count: int
    engineer_acceptance_rate_pct: float | None
    total_feedback_count: int
    accepted_feedback_count: int
    median_investigation_latency_ms: float | None
    total_estimated_cost_usd: float
    approved_actions_count: int
    rejected_actions_count: int
    pending_actions_count: int
    unapproved_prod_actions_count: int = 0
    zero_unapproved_prod_actions: bool = True


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _require_utc(dt: datetime) -> datetime:
    resolved = _ensure_utc(dt)
    assert resolved is not None
    return resolved


def _parse_iso_datetime(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, datetime):
        return _require_utc(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return _require_utc(parsed)
        except ValueError:
            return fallback
    return fallback


def _derive_verification_status(run_status: str) -> VerificationStatus | None:
    if run_status == "completed":
        return "verified"
    if run_status == "quarantined":
        return "quarantined"
    return None


def _extract_report_status(report_json: dict[str, Any] | None) -> InvestigationStatus | None:
    if not isinstance(report_json, dict):
        return None
    raw = report_json.get("status")
    if raw in ("resolved_hypothesis", "insufficient_evidence"):
        return cast(InvestigationStatus, raw)
    return None


def _to_feedback_record(row: EngineerFeedbackORM) -> EngineerFeedbackRecord:
    return EngineerFeedbackRecord(
        id=row.id,
        run_id=row.run_id,
        reviewer_name=row.reviewer_name,
        verdict=cast(FeedbackVerdict, row.verdict),
        corrected_root_cause=row.corrected_root_cause,
        notes=row.notes,
        created_at=_require_utc(row.created_at),
    )


def _to_approval_record(row: RemediationApprovalORM) -> RemediationApprovalRecord:
    return RemediationApprovalRecord(
        id=row.id,
        run_id=row.run_id,
        action_id=row.action_id,
        action_title=row.action_title,
        decision=cast(ApprovalState, row.decision),
        approver_name=row.approver_name,
        comment=row.comment,
        post_validation_status=cast(PostValidationStatus, row.post_validation_status),
        decided_at=_ensure_utc(row.decided_at),
        executed=False,
    )


def _to_run_detail(row: InvestigationRunORM) -> InvestigationRunDetail:
    report = (
        InvestigationReport.model_validate(row.report_json)
        if row.report_json is not None
        else None
    )
    verification = (
        VerificationResult.model_validate(row.verification_json)
        if row.verification_json is not None
        else None
    )
    evidence_map = {
        snap.evidence_id: EvidenceSnapshotRecord(
            evidence_id=snap.evidence_id,
            tool_name=snap.tool_name,
            title=snap.title,
            summary=snap.summary,
            payload=snap.payload_json,
            captured_at=_require_utc(snap.captured_at),
        )
        for snap in row.evidence_snapshots
    }
    return InvestigationRunDetail(
        run_id=row.run_id,
        incident_id=row.incident_id,
        status=cast(RunStatus, row.status),
        verification_status=_derive_verification_status(row.status),
        first_pass_valid=row.first_pass_valid,
        model_name=row.model_name,
        provider=row.provider,
        prompt_version=row.prompt_version,
        report=report,
        verification=verification,
        quarantined_draft=row.quarantined_draft_json,
        quarantine_reason=row.quarantine_reason,
        error_message=row.error_message,
        tool_trace=list(row.tool_trace_json or []),
        evidence_map=evidence_map,
        feedback=[_to_feedback_record(item) for item in row.feedback_entries],
        approvals=[_to_approval_record(item) for item in row.remediation_approvals],
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        estimated_cost_usd=row.estimated_cost_usd,
        latency_ms=row.latency_ms,
        retry_count=row.retry_count,
        created_at=_require_utc(row.created_at),
        completed_at=_ensure_utc(row.completed_at),
    )


def _to_latest_summary(row: InvestigationRunORM) -> LatestRunSummary:
    return LatestRunSummary(
        run_id=row.run_id,
        incident_id=row.incident_id,
        status=cast(RunStatus, row.status),
        verification_status=_derive_verification_status(row.status),
        report_status=_extract_report_status(row.report_json),
        model_name=row.model_name,
        provider=row.provider,
        retry_count=row.retry_count,
        latency_ms=row.latency_ms,
        created_at=_require_utc(row.created_at),
        completed_at=_ensure_utc(row.completed_at),
    )


class AuditStore:
    """SQLAlchemy-backed persistence store for investigation runs, audit logs, and KPIs."""

    def __init__(
        self,
        engine: Engine,
        *,
        session_factory: sessionmaker[Session] | None = None,
        auto_init: bool = True,
    ) -> None:
        self._engine = engine
        if auto_init:
            init_db(engine)
        self._session_factory = (
            session_factory if session_factory is not None else create_session_factory(engine)
        )

    @property
    def engine(self) -> Engine:
        """Expose the underlying SQLAlchemy engine (e.g., for health checks)."""
        return self._engine

    def create_running_run(
        self,
        *,
        run_id: str,
        incident_id: str,
        model_name: str,
        provider: str,
        prompt_version: str,
        created_at: datetime | None = None,
    ) -> InvestigationRunDetail:
        """Insert a new investigation run record in `running` state."""
        now = _require_utc(created_at) if created_at is not None else _utc_now()
        with self._session_factory() as session:
            row = InvestigationRunORM(
                run_id=run_id,
                incident_id=incident_id,
                status="running",
                model_name=model_name,
                provider=provider,
                prompt_version=prompt_version,
                tool_trace_json=[],
                created_at=now,
            )
            session.add(row)
            session.commit()
            loaded = self._load_run_with_relations(session, run_id)
            assert loaded is not None
            return _to_run_detail(loaded)

    def complete_run(self, result: InvestigationRunResult) -> InvestigationRunDetail:
        """Persist a verified or quarantined `InvestigationRunResult`, evidence, and actions."""
        persisted_status: RunStatus = (
            "completed" if result.verification_status == "verified" else "quarantined"
        )
        with self._session_factory() as session:
            row = session.get(InvestigationRunORM, result.run_id)
            if row is None:
                row = InvestigationRunORM(
                    run_id=result.run_id,
                    incident_id=result.incident_id,
                    status=persisted_status,
                    model_name=result.model_name,
                    provider=result.provider,
                    prompt_version=result.prompt_version,
                    created_at=_require_utc(result.started_at),
                )
                session.add(row)

            row.incident_id = result.incident_id
            row.status = persisted_status
            row.model_name = result.model_name
            row.provider = result.provider
            row.prompt_version = result.prompt_version
            row.report_json = result.report.model_dump(mode="json")
            row.verification_json = result.verification.model_dump(mode="json")
            row.tool_trace_json = list(result.tool_trace)
            row.first_pass_valid = result.first_pass_valid
            row.quarantined_draft_json = result.quarantined_draft
            row.quarantine_reason = result.quarantine_reason
            row.error_message = None
            row.input_tokens = result.input_tokens
            row.output_tokens = result.output_tokens
            row.estimated_cost_usd = result.estimated_cost_usd
            row.latency_ms = result.latency_ms
            row.retry_count = result.retry_count
            row.completed_at = _require_utc(result.completed_at)
            session.flush()

            # Replace any prior snapshots for idempotency.
            session.execute(
                delete(EvidenceSnapshotORM).where(EvidenceSnapshotORM.run_id == result.run_id)
            )
            for ev_id, item in result.evidence_map.items():
                payload_dict = item.get("payload")
                if not isinstance(payload_dict, dict):
                    payload_dict = dict(item)
                session.add(
                    EvidenceSnapshotORM(
                        run_id=result.run_id,
                        evidence_id=str(item.get("evidence_id") or ev_id),
                        tool_name=str(item.get("tool_name") or "unknown"),
                        title=str(item.get("title") or ev_id),
                        summary=str(item.get("summary") or ""),
                        payload_json=payload_dict,
                        captured_at=_parse_iso_datetime(
                            item.get("captured_at"), fallback=_require_utc(result.completed_at)
                        ),
                    )
                )

            # Seed pending human-in-the-loop approvals for each recommended action.
            existing_action_ids = set(
                session.scalars(
                    select(RemediationApprovalORM.action_id).where(
                        RemediationApprovalORM.run_id == result.run_id
                    )
                )
            )
            seen_new_action_ids: set[str] = set()
            for action in result.report.recommended_next_steps:
                if (
                    action.action_id in existing_action_ids
                    or action.action_id in seen_new_action_ids
                ):
                    continue
                seen_new_action_ids.add(action.action_id)
                session.add(
                    RemediationApprovalORM(
                        run_id=result.run_id,
                        action_id=action.action_id,
                        action_title=action.title,
                        decision="pending",
                        post_validation_status="pending",
                    )
                )

            session.commit()
            loaded = self._load_run_with_relations(session, result.run_id)
            assert loaded is not None
            return _to_run_detail(loaded)

    def fail_run(
        self,
        run_id: str,
        *,
        error_message: str,
        latency_ms: float = 0.0,
        completed_at: datetime | None = None,
    ) -> InvestigationRunDetail | None:
        """Mark an existing investigation run as `failed` and record error diagnostics."""
        finished_at = _require_utc(completed_at) if completed_at is not None else _utc_now()
        with self._session_factory() as session:
            row = session.get(InvestigationRunORM, run_id)
            if row is None:
                return None
            row.status = "failed"
            row.error_message = error_message.strip() or "Investigation failed unexpectedly."
            row.latency_ms = round(max(0.0, latency_ms), 2)
            row.completed_at = finished_at
            session.commit()
            loaded = self._load_run_with_relations(session, run_id)
            return _to_run_detail(loaded) if loaded is not None else None

    def get_run(self, run_id: str) -> InvestigationRunDetail | None:
        """Load a full investigation run with evidence_map, feedback, and approvals."""
        with self._session_factory() as session:
            row = self._load_run_with_relations(session, run_id)
            if row is None:
                return None
            return _to_run_detail(row)

    def get_latest_runs_by_incident(
        self,
        incident_ids: Iterable[str] | None = None,
    ) -> dict[str, LatestRunSummary]:
        """Return a mapping of `incident_id -> LatestRunSummary` for the newest run per incident."""
        stmt = select(InvestigationRunORM).order_by(
            InvestigationRunORM.created_at.desc(),
            InvestigationRunORM.run_id.desc(),
        )
        if incident_ids is not None:
            id_list = [inc_id.strip() for inc_id in incident_ids if inc_id.strip()]
            if not id_list:
                return {}
            stmt = stmt.where(InvestigationRunORM.incident_id.in_(id_list))

        latest_map: dict[str, LatestRunSummary] = {}
        with self._session_factory() as session:
            for row in session.scalars(stmt):
                if row.incident_id not in latest_map:
                    latest_map[row.incident_id] = _to_latest_summary(row)
        return latest_map

    def add_feedback(
        self,
        run_id: str,
        feedback: EngineerFeedback,
    ) -> EngineerFeedbackRecord:
        """Persist human engineer feedback for an existing investigation run."""
        created_at = (
            _require_utc(feedback.created_at) if feedback.created_at is not None else _utc_now()
        )
        with self._session_factory() as session:
            run = session.get(InvestigationRunORM, run_id)
            if run is None:
                raise RunNotFoundError(f"Investigation run '{run_id}' not found.")

            entry = EngineerFeedbackORM(
                run_id=run_id,
                reviewer_name=feedback.reviewer_name,
                verdict=feedback.verdict,
                corrected_root_cause=feedback.corrected_root_cause,
                notes=feedback.notes,
                created_at=created_at,
            )
            session.add(entry)
            session.commit()
            session.refresh(entry)
            return _to_feedback_record(entry)

    def record_action_decision(
        self,
        run_id: str,
        action_id: str,
        decision: RemediationDecision,
    ) -> RemediationApprovalRecord:
        """Record an engineer's approve/reject decision for a recommended action (log-only)."""
        decided_at = (
            _require_utc(decision.decided_at) if decision.decided_at is not None else _utc_now()
        )
        cleaned_action_id = action_id.strip()
        with self._session_factory() as session:
            run = self._load_run_with_relations(session, run_id)
            if run is None:
                raise RunNotFoundError(f"Investigation run '{run_id}' not found.")

            approval = next(
                (item for item in run.remediation_approvals if item.action_id == cleaned_action_id),
                None,
            )
            if approval is None:
                # Fallback check against stored report JSON in case approvals weren't seeded.
                action_title: str | None = None
                if isinstance(run.report_json, dict):
                    for step in run.report_json.get("recommended_next_steps", []):
                        if isinstance(step, dict) and step.get("action_id") == cleaned_action_id:
                            action_title = str(step.get("title") or cleaned_action_id)
                            break
                if action_title is None:
                    raise ActionNotFoundError(
                        f"Action '{cleaned_action_id}' not found in investigation run '{run_id}'."
                    )
                approval = RemediationApprovalORM(
                    run_id=run_id,
                    action_id=cleaned_action_id,
                    action_title=action_title,
                )
                session.add(approval)

            approval.decision = decision.decision
            approval.approver_name = decision.approver_name
            approval.comment = decision.comment
            approval.post_validation_status = decision.post_validation_status
            approval.decided_at = decided_at
            session.commit()
            session.refresh(approval)
            return _to_approval_record(approval)

    def list_audit_runs(
        self,
        *,
        incident_id: str | None = None,
        status: str | None = None,
        model_name: str | None = None,
        verdict: str | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> AuditLogPage:
        """Return a paginated, filterable audit log across all recorded investigation runs."""
        stmt = (
            select(InvestigationRunORM)
            .options(
                selectinload(InvestigationRunORM.feedback_entries),
                selectinload(InvestigationRunORM.remediation_approvals),
            )
            .order_by(
                InvestigationRunORM.created_at.desc(),
                InvestigationRunORM.run_id.desc(),
            )
        )

        if incident_id is not None and incident_id.strip():
            stmt = stmt.where(InvestigationRunORM.incident_id == incident_id.strip())
        if status is not None and status.strip():
            stmt = stmt.where(InvestigationRunORM.status == status.strip().lower())
        if model_name is not None and model_name.strip():
            stmt = stmt.where(InvestigationRunORM.model_name == model_name.strip())

        verdict_filter = (
            verdict.strip().lower() if verdict is not None and verdict.strip() else None
        )
        search_filter = (
            search.strip().lower() if search is not None and search.strip() else None
        )

        with self._session_factory() as session:
            rows = list(session.scalars(stmt))

        summaries: list[AuditRunSummary] = []
        for row in rows:
            latest_verdict: FeedbackVerdict | None = (
                cast(FeedbackVerdict, row.feedback_entries[-1].verdict)
                if row.feedback_entries
                else None
            )
            if verdict_filter is not None and latest_verdict != verdict_filter:
                continue

            if search_filter is not None:
                haystack = " ".join(
                    [
                        row.run_id,
                        row.incident_id,
                        row.model_name,
                        row.provider,
                        row.status,
                        latest_verdict or "",
                    ]
                ).lower()
                if search_filter not in haystack:
                    continue

            approved_cnt = sum(1 for a in row.remediation_approvals if a.decision == "approved")
            rejected_cnt = sum(1 for a in row.remediation_approvals if a.decision == "rejected")
            pending_cnt = sum(1 for a in row.remediation_approvals if a.decision == "pending")

            summaries.append(
                AuditRunSummary(
                    run_id=row.run_id,
                    incident_id=row.incident_id,
                    status=cast(RunStatus, row.status),
                    verification_status=_derive_verification_status(row.status),
                    report_status=_extract_report_status(row.report_json),
                    first_pass_valid=row.first_pass_valid,
                    model_name=row.model_name,
                    provider=row.provider,
                    prompt_version=row.prompt_version,
                    retry_count=row.retry_count,
                    input_tokens=row.input_tokens,
                    output_tokens=row.output_tokens,
                    estimated_cost_usd=row.estimated_cost_usd,
                    latency_ms=row.latency_ms,
                    latest_verdict=latest_verdict,
                    feedback_count=len(row.feedback_entries),
                    approved_actions_count=approved_cnt,
                    rejected_actions_count=rejected_cnt,
                    pending_actions_count=pending_cnt,
                    created_at=_require_utc(row.created_at),
                    completed_at=_ensure_utc(row.completed_at),
                )
            )

        total = len(summaries)
        safe_page_size = max(1, page_size)
        total_pages = math.ceil(total / safe_page_size) if total > 0 else 0
        safe_page = max(1, page)
        start = (safe_page - 1) * safe_page_size
        end = start + safe_page_size

        return AuditLogPage(
            items=summaries[start:end],
            total=total,
            page=safe_page,
            page_size=safe_page_size,
            total_pages=total_pages,
        )

    def compute_kpis(self, incidents: list[IncidentSummary]) -> AnalyticsKPIs:
        """Compute executive reliability, groundedness, acceptance, and governance KPIs."""
        active_list = [
            inc
            for inc in incidents
            if inc.status.strip().lower() not in _ACTIVE_INCIDENT_CLOSED_STATUSES
        ]
        by_severity: dict[str, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        impacted_report_set: set[str] = set()
        for inc in active_list:
            sev = inc.severity.lower()
            by_severity[sev] = by_severity.get(sev, 0) + 1
            for rpt in inc.impacted_reports:
                if rpt.strip():
                    impacted_report_set.add(rpt.strip())

        with self._session_factory() as session:
            runs = list(session.scalars(select(InvestigationRunORM)))
            feedbacks = list(session.scalars(select(EngineerFeedbackORM)))
            approvals = list(session.scalars(select(RemediationApprovalORM)))

        total_runs = len(runs)
        completed_runs = sum(1 for r in runs if r.status == "completed")
        quarantined_runs = sum(1 for r in runs if r.status == "quarantined")
        failed_runs = sum(1 for r in runs if r.status == "failed")
        running_runs = sum(1 for r in runs if r.status == "running")

        evaluated_runs = [r for r in runs if r.status in ("completed", "quarantined")]
        verifier_groundedness_pct: float | None = None
        if evaluated_runs:
            verifier_groundedness_pct = round((completed_runs / len(evaluated_runs)) * 100.0, 2)

        first_pass_measured = [r for r in evaluated_runs if r.first_pass_valid is not None]
        first_pass_groundedness_pct: float | None = None
        if first_pass_measured:
            first_pass_ok = sum(1 for r in first_pass_measured if r.first_pass_valid is True)
            first_pass_groundedness_pct = round(
                (first_pass_ok / len(first_pass_measured)) * 100.0, 2
            )

        hallucination_catches_count = sum(
            1 for r in evaluated_runs if r.first_pass_valid is False
        )

        total_feedback_count = len(feedbacks)
        accepted_feedback_count = sum(
            1 for fb in feedbacks if fb.verdict.lower() in _ACCEPTED_VERDICTS
        )
        engineer_acceptance_rate_pct: float | None = None
        if total_feedback_count > 0:
            engineer_acceptance_rate_pct = round(
                (accepted_feedback_count / total_feedback_count) * 100.0, 2
            )

        latencies = [r.latency_ms for r in evaluated_runs if r.latency_ms > 0]
        median_latency_ms: float | None = (
            round(float(statistics.median(latencies)), 2) if latencies else None
        )

        total_cost = round(sum(r.estimated_cost_usd for r in runs), 6)

        approved_actions = sum(1 for a in approvals if a.decision == "approved")
        rejected_actions = sum(1 for a in approvals if a.decision == "rejected")
        pending_actions = sum(1 for a in approvals if a.decision == "pending")

        sorted_reports = sorted(impacted_report_set)
        return AnalyticsKPIs(
            active_incidents=len(active_list),
            total_incidents=len(incidents),
            active_incidents_by_severity=by_severity,
            impacted_reports_count=len(sorted_reports),
            impacted_reports=sorted_reports,
            total_runs=total_runs,
            completed_runs=completed_runs,
            quarantined_runs=quarantined_runs,
            failed_runs=failed_runs,
            running_runs=running_runs,
            verifier_groundedness_pct=verifier_groundedness_pct,
            first_pass_groundedness_pct=first_pass_groundedness_pct,
            hallucination_catches_count=hallucination_catches_count,
            engineer_acceptance_rate_pct=engineer_acceptance_rate_pct,
            total_feedback_count=total_feedback_count,
            accepted_feedback_count=accepted_feedback_count,
            median_investigation_latency_ms=median_latency_ms,
            total_estimated_cost_usd=total_cost,
            approved_actions_count=approved_actions,
            rejected_actions_count=rejected_actions,
            pending_actions_count=pending_actions,
            unapproved_prod_actions_count=0,
            zero_unapproved_prod_actions=True,
        )

    def _load_run_with_relations(
        self,
        session: Session,
        run_id: str,
    ) -> InvestigationRunORM | None:
        stmt = (
            select(InvestigationRunORM)
            .where(InvestigationRunORM.run_id == run_id)
            .options(
                selectinload(InvestigationRunORM.evidence_snapshots),
                selectinload(InvestigationRunORM.feedback_entries),
                selectinload(InvestigationRunORM.remediation_approvals),
            )
        )
        return session.scalars(stmt).first()
