"""Core domain, investigation output, verification, and governance schemas."""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

ActionType = Literal[
    "schema_change",
    "etl_rerun",
    "data_backfill",
    "upstream_escalation",
    "rule_calibration",
    "manual_investigation",
]
ConfidenceLevel = Literal["low", "medium", "high"]
RiskLevel = Literal["low", "medium", "high"]
InvestigationStatus = Literal["resolved_hypothesis", "insufficient_evidence"]
VerificationIssueCode = Literal[
    "HALLUCINATED_EVIDENCE_ID",
    "EMPTY_CONFIRMED_FACTS",
    "EMPTY_PROBABLE_CAUSES",
    "UNVERIFIED_ASSET",
]
FeedbackVerdict = Literal["accurate", "partially_accurate", "hallucinated", "unhelpful"]
RemediationDecisionStatus = Literal["approved", "rejected"]
PostValidationStatus = Literal["pending", "passed", "failed"]


def _require_non_blank(value: str, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be blank.")
    return stripped


class ConfirmedFact(BaseModel):
    """An objective observation directly grounded in recorded tool evidence."""

    statement: str
    evidence_ids: list[str] = Field(min_length=1)

    @field_validator("statement")
    @classmethod
    def validate_statement(cls, value: str) -> str:
        return _require_non_blank(value, "statement")


class ProbableCause(BaseModel):
    """A root-cause hypothesis separated from confirmed facts."""

    hypothesis: str
    confidence: ConfidenceLevel
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    is_speculative: bool = False

    @field_validator("hypothesis")
    @classmethod
    def validate_hypothesis(cls, value: str) -> str:
        return _require_non_blank(value, "hypothesis")

    @model_validator(mode="after")
    def validate_evidence_grounding(self) -> Self:
        if not self.is_speculative and len(self.supporting_evidence_ids) == 0:
            raise ValueError(
                "Non-speculative probable causes must include at least one supporting evidence ID."
            )
        if self.confidence == "high" and len(self.supporting_evidence_ids) == 0:
            raise ValueError(
                "High-confidence probable causes must include at least one supporting evidence ID."
            )
        return self


class RecommendedAction(BaseModel):
    """A safe, human-approved operational remediation recommendation."""

    action_id: str
    title: str
    action_type: ActionType
    target_asset: str
    risk_level: RiskLevel
    preconditions: list[str] = Field(default_factory=list)
    post_action_validation: str
    requires_human_approval: bool = True

    @field_validator("action_id", "title", "target_asset", "post_action_validation")
    @classmethod
    def validate_non_blank_fields(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "field")
        return _require_non_blank(value, str(field_name))

    @field_validator("requires_human_approval")
    @classmethod
    def enforce_human_approval(cls, value: bool) -> bool:
        if not value:
            raise ValueError(
                "requires_human_approval must be True; autonomous production actions are forbidden."
            )
        return True


class InvestigationReport(BaseModel):
    """Structured, evidence-grounded output of an AI incident investigation."""

    incident_id: str
    status: InvestigationStatus
    summary: str
    confirmed_facts: list[ConfirmedFact]
    probable_causes: list[ProbableCause]
    impacted_assets: list[str]
    recommended_next_steps: list[RecommendedAction]
    missing_information: list[str] = Field(default_factory=list)

    @field_validator("incident_id", "summary")
    @classmethod
    def validate_non_blank_strings(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "field")
        return _require_non_blank(value, str(field_name))

    @model_validator(mode="after")
    def validate_status_invariants(self) -> Self:
        if self.status == "insufficient_evidence":
            if any(not cause.is_speculative for cause in self.probable_causes):
                raise ValueError(
                    "All probable causes must have is_speculative=True "
                    "when status is 'insufficient_evidence'."
                )
        elif self.status == "resolved_hypothesis":
            if len(self.confirmed_facts) == 0:
                raise ValueError(
                    "confirmed_facts must contain at least one item "
                    "when status is 'resolved_hypothesis'."
                )
            if len(self.probable_causes) == 0:
                raise ValueError(
                    "probable_causes must contain at least one item "
                    "when status is 'resolved_hypothesis'."
                )
        return self


class VerificationIssue(BaseModel):
    """A single deterministic policy or citation violation found in a draft report."""

    code: VerificationIssueCode
    message: str
    offending_value: str | None = None


class VerificationResult(BaseModel):
    """Outcome of deterministic anti-hallucination verification for a report."""

    is_valid: bool
    issues: list[VerificationIssue]
    cited_ids: list[str]
    unused_evidence_ids: list[str]


class EngineerFeedback(BaseModel):
    """Human engineer review verdict for an investigation run."""

    reviewer_name: str
    verdict: FeedbackVerdict
    corrected_root_cause: str | None = None
    notes: str | None = None
    created_at: datetime | None = None

    @field_validator("reviewer_name")
    @classmethod
    def validate_reviewer_name(cls, value: str) -> str:
        return _require_non_blank(value, "reviewer_name")


class RemediationDecision(BaseModel):
    """Human-in-the-loop approval or rejection decision for a recommended action."""

    decision: RemediationDecisionStatus
    approver_name: str
    comment: str | None = None
    post_validation_status: PostValidationStatus = "pending"
    decided_at: datetime | None = None

    @field_validator("approver_name")
    @classmethod
    def validate_approver_name(cls, value: str) -> str:
        return _require_non_blank(value, "approver_name")
