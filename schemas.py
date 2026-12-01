from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ConfirmedFact(BaseModel):
    statement: str
    evidence_ids: list[str] = Field(min_length=1)


class ProbableCause(BaseModel):
    hypothesis: str
    confidence: Literal["low", "medium", "high"]
    supporting_evidence_ids: list[str]
    is_speculative: bool = False


class InvestigationReport(BaseModel):
    incident_id: str
    status: Literal["resolved_hypothesis", "insufficient_evidence"]
    summary: str
    confirmed_facts: list[ConfirmedFact]
    probable_causes: list[ProbableCause]
    impacted_assets: list[str]
    recommended_next_steps: list[str]

    @model_validator(mode="after")
    def check_probable_causes_when_insufficient(self) -> "InvestigationReport":
        if self.status == "insufficient_evidence":
            if any(not cause.is_speculative for cause in self.probable_causes):
                raise ValueError(
                    "All probable causes must be flagged with is_speculative=True "
                    "when status is 'insufficient_evidence'."
                )
        return self

    @model_validator(mode="after")
    def check_resolved_with_facts(self) -> "InvestigationReport":
        if self.status == "resolved_hypothesis":
            if len(self.confirmed_facts) == 0:
                raise ValueError(
                    "Confirmed facts must be at least 1 "
                    "when status is 'resolved_hypothesis'."
                )
        return self

    @model_validator(mode="after")
    def check_high_confidence_without_evidence(self) -> "InvestigationReport":
        for cause in self.probable_causes:
            if cause.confidence == "high":
                if len(cause.supporting_evidence_ids) == 0:
                    raise ValueError("High confidence causes must have supporting evidence.")
        return self
