"""SQLAlchemy 2.0 ORM models for operational investigation audit and governance state."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for operational app database tables."""


class InvestigationRunORM(Base):
    """Persistent audit record of a single AI incident investigation run."""

    __tablename__ = "investigation_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    incident_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False, default="running")
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)

    report_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    verification_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    tool_trace_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    first_pass_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    quarantined_draft_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    quarantine_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    evidence_snapshots: Mapped[list[EvidenceSnapshotORM]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="EvidenceSnapshotORM.id",
    )
    feedback_entries: Mapped[list[EngineerFeedbackORM]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="EngineerFeedbackORM.created_at",
    )
    remediation_approvals: Mapped[list[RemediationApprovalORM]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="RemediationApprovalORM.id",
    )


class EvidenceSnapshotORM(Base):
    """Immutable sanitized evidence snapshot captured in a run's EvidenceLedger."""

    __tablename__ = "evidence_snapshots"
    __table_args__ = (
        UniqueConstraint("run_id", "evidence_id", name="uq_evidence_snapshot_run_ev_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("investigation_runs.run_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    evidence_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    run: Mapped[InvestigationRunORM] = relationship(back_populates="evidence_snapshots")


class EngineerFeedbackORM(Base):
    """Human engineer quality verdict and optional corrected root cause for a run."""

    __tablename__ = "engineer_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("investigation_runs.run_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    reviewer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    verdict: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    corrected_root_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    run: Mapped[InvestigationRunORM] = relationship(back_populates="feedback_entries")


class RemediationApprovalORM(Base):
    """Human-in-the-loop log-only approval state for each recommended remediation action."""

    __tablename__ = "remediation_approvals"
    __table_args__ = (
        UniqueConstraint("run_id", "action_id", name="uq_remediation_approval_run_action_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("investigation_runs.run_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    action_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action_title: Mapped[str] = mapped_column(String(255), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    approver_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    post_validation_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending"
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    run: Mapped[InvestigationRunORM] = relationship(back_populates="remediation_approvals")
