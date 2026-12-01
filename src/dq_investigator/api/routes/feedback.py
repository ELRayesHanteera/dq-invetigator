"""Human-in-the-loop engineer feedback and remediation approval routes (strictly log-only)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from dq_investigator.api.deps import StoreDep
from dq_investigator.api.schemas import EngineerFeedbackRecord, RemediationApprovalRecord
from dq_investigator.schemas import EngineerFeedback, RemediationDecision
from dq_investigator.storage.store import ActionNotFoundError, RunNotFoundError

router = APIRouter(prefix="/api/investigations", tags=["feedback"])


@router.post(
    "/{run_id}/feedback",
    status_code=status.HTTP_201_CREATED,
    response_model=EngineerFeedbackRecord,
)
def submit_engineer_feedback(
    run_id: str,
    payload: EngineerFeedback,
    store: StoreDep,
) -> EngineerFeedbackRecord:
    """Persist an engineer's review verdict and optional root-cause correction."""
    try:
        return store.add_feedback(run_id, payload)
    except RunNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post(
    "/{run_id}/actions/{action_id}/decision",
    response_model=RemediationApprovalRecord,
)
def decide_remediation_action(
    run_id: str,
    action_id: str,
    payload: RemediationDecision,
    store: StoreDep,
) -> RemediationApprovalRecord:
    """Record a human approve/reject decision for a recommended action without executing SQL."""
    try:
        return store.record_action_decision(run_id, action_id, payload)
    except (RunNotFoundError, ActionNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
