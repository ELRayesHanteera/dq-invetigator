"""Verifier-gated AI InvestigationRunner with live event callbacks and quarantine fallback."""

from __future__ import annotations

import asyncio
import inspect
import time
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from dq_investigator.agent.model_factory import estimate_cost_usd, resolve_model_name
from dq_investigator.agent.prompts import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    build_correction_prompt,
    build_user_prompt,
)
from dq_investigator.config import Settings
from dq_investigator.repositories.base import DataReliabilityRepository
from dq_investigator.schemas import (
    ConfirmedFact,
    InvestigationReport,
    RecommendedAction,
    VerificationResult,
)
from dq_investigator.tools.evidence_ledger import EvidenceLedger
from dq_investigator.tools.investigator_tools import (
    AgentDeps,
    EventCallback,
    register_investigator_tools,
)
from dq_investigator.verifier import verify_report

VerificationStatus = Literal["verified", "quarantined"]


class InvestigationRunResult(BaseModel):
    """Complete verified (or quarantined) output and telemetry for a single investigation run."""

    run_id: str
    incident_id: str
    report: InvestigationReport
    verification: VerificationResult
    verification_status: VerificationStatus
    first_pass_valid: bool
    quarantined_draft: dict[str, Any] | None = None
    quarantine_reason: str | None = None
    model_name: str
    provider: str
    prompt_version: str = PROMPT_VERSION
    evidence_map: dict[str, dict[str, Any]] = Field(default_factory=dict)
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    tool_calls_count: int = 0
    retry_count: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    started_at: datetime
    completed_at: datetime


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def _dispatch_event(callback: EventCallback | None, event: dict[str, Any]) -> None:
    if callback is None:
        return
    maybe_awaitable = callback(event)
    if inspect.isawaitable(maybe_awaitable):
        await maybe_awaitable


def _infer_provider_name(model: Model, fallback: str) -> str:
    system = getattr(model, "system", None)
    if isinstance(system, str) and system.strip():
        return system.strip()
    return fallback


def _build_quarantine_fallback_report(
    incident_id: str,
    ledger: EvidenceLedger,
    verification: VerificationResult,
    max_retries: int,
) -> InvestigationReport:
    """Construct a deterministic, guaranteed-valid `insufficient_evidence` fallback report."""
    issue_descriptions = [f"[{issue.code}] {issue.message}" for issue in verification.issues]

    # Ground at most one deterministic fact ONLY if the incident record itself is in the ledger.
    confirmed_facts: list[ConfirmedFact] = []
    target_asset = incident_id
    for ev_id in sorted(ledger.valid_ids):
        if ev_id.startswith("EV-INC-"):
            item = ledger.items[ev_id]
            root_table = item.payload.get("root_table")
            if isinstance(root_table, str) and root_table.strip():
                target_asset = root_table.strip()
            confirmed_facts.append(
                ConfirmedFact(
                    statement=(
                        f"Incident record captured ({item.title}): {item.summary}"
                    ),
                    evidence_ids=[ev_id],
                )
            )
            break

    missing_information = [
        (
            f"AI draft report failed deterministic evidence verification after "
            f"{max_retries} self-correction retry attempt(s) and was quarantined."
        ),
        *issue_descriptions,
        "Manual engineer review of raw EvidenceLedger telemetry is required before action.",
    ]

    fallback = InvestigationReport(
        incident_id=incident_id,
        status="insufficient_evidence",
        summary=(
            f"Investigation draft for {incident_id} was quarantined because it failed "
            f"deterministic evidence verification after {max_retries} retry attempt(s). "
            "No unverified root-cause hypothesis has been emitted; review the recorded "
            "evidence and quarantine diagnostics manually."
        ),
        confirmed_facts=confirmed_facts,
        probable_causes=[],
        impacted_assets=[],
        recommended_next_steps=[
            RecommendedAction(
                action_id="ACT-QUARANTINE-1",
                title="Perform manual incident triage and review quarantined AI diagnostics",
                action_type="manual_investigation",
                target_asset=target_asset,
                risk_level="low",
                preconditions=[
                    "Inspect raw EvidenceLedger records captured during this run",
                    "Review quarantine verification issue diagnostics in the audit log",
                ],
                post_action_validation=(
                    "Document verified root cause and run applicable Soda/Doris validation checks "
                    "before approving any remediation."
                ),
                requires_human_approval=True,
            )
        ],
        missing_information=missing_information,
    )

    # Safety invariant check: the deterministic fallback MUST pass verify_report.
    fallback_check = verify_report(
        fallback,
        valid_evidence_ids=ledger.valid_ids,
        known_assets=ledger.known_assets,
    )
    if not fallback_check.is_valid:
        raise RuntimeError(
            f"Internal invariant violation: quarantine fallback failed verification: "
            f"{fallback_check.issues}"
        )
    return fallback


class InvestigationRunner:
    """Orchestrates read-only agent investigation, live events, verifier retries, and quarantine."""

    def __init__(
        self,
        repo: DataReliabilityRepository,
        model: Model,
        settings: Settings | None = None,
        *,
        provider_name: str | None = None,
    ) -> None:
        self.repo = repo
        self.model = model
        self.settings = settings if settings is not None else Settings()
        self.model_name = resolve_model_name(model, fallback=self.settings.llm_model)
        self.provider_name = provider_name or _infer_provider_name(
            model, fallback=self.settings.llm_provider
        )
        self._agent: Agent[AgentDeps, InvestigationReport] = Agent(
            model=self.model,
            deps_type=AgentDeps,
            output_type=InvestigationReport,
            system_prompt=SYSTEM_PROMPT,
            retries=2,
        )
        register_investigator_tools(self._agent)

    async def run(
        self,
        incident_id: str,
        on_event: EventCallback | None = None,
        *,
        run_id: str | None = None,
    ) -> InvestigationRunResult:
        """Execute an end-to-end verified investigation for a single incident.

        Args:
            incident_id: Target incident identifier (e.g., `INC-2026-001`).
            on_event: Optional sync or async callback receiving structured lifecycle and tool
                events (used by SSE streaming and CLI live trace rendering).
            run_id: Optional externally generated run ID (e.g., from FastAPI endpoint).

        Returns:
            `InvestigationRunResult` containing either a verified `InvestigationReport` or a
            deterministic quarantined fallback plus complete audit telemetry.
        """
        cleaned_incident_id = incident_id.strip()
        resolved_run_id = run_id or f"RUN-{uuid4().hex[:12].upper()}"
        started_at = _utc_now()
        started_perf = time.perf_counter()
        deadline = started_perf + float(self.settings.agent_timeout_sec)

        ledger = EvidenceLedger()

        async def _scoped_event_callback(event: dict[str, Any]) -> None:
            enriched = {
                "run_id": resolved_run_id,
                "incident_id": cleaned_incident_id,
                **event,
            }
            await _dispatch_event(on_event, enriched)

        deps = AgentDeps(
            repo=self.repo,
            ledger=ledger,
            event_callback=_scoped_event_callback if on_event is not None else None,
            max_tool_calls=self.settings.max_tool_calls,
        )

        await _scoped_event_callback(
            {
                "event_type": "investigation_started",
                "model_name": self.model_name,
                "provider": self.provider_name,
                "prompt_version": PROMPT_VERSION,
                "max_tool_calls": self.settings.max_tool_calls,
                "max_verification_retries": self.settings.max_verification_retries,
                "timestamp": started_at.isoformat(),
            }
        )

        usage_limits = UsageLimits(request_limit=max(20, self.settings.max_tool_calls * 3))
        total_input_tokens = 0
        total_output_tokens = 0
        total_provider_cost = 0.0
        retry_count = 0

        try:
            initial_timeout = max(0.05, deadline - time.perf_counter())
            run_result = await asyncio.wait_for(
                self._agent.run(
                    build_user_prompt(cleaned_incident_id),
                    deps=deps,
                    usage_limits=usage_limits,
                ),
                timeout=initial_timeout,
            )

            run_usage = run_result.usage
            total_input_tokens += run_usage.input_tokens
            total_output_tokens += run_usage.output_tokens
            if run_usage.cost is not None:
                total_provider_cost += float(run_usage.cost)

            draft_report: InvestigationReport = run_result.output
            message_history: list[ModelMessage] = list(run_result.all_messages())

            verification = verify_report(
                draft_report,
                valid_evidence_ids=ledger.valid_ids,
                known_assets=ledger.known_assets,
            )
            first_pass_valid = verification.is_valid

            await _scoped_event_callback(
                {
                    "event_type": "verification_checked",
                    "attempt": 0,
                    "is_valid": verification.is_valid,
                    "issue_count": len(verification.issues),
                    "issues": [issue.model_dump(mode="json") for issue in verification.issues],
                    "cited_ids": verification.cited_ids,
                    "unused_evidence_ids": verification.unused_evidence_ids,
                    "timestamp": _utc_now().isoformat(),
                }
            )

            # Deterministic verifier-gated self-correction loop.
            for attempt in range(1, self.settings.max_verification_retries + 1):
                if verification.is_valid:
                    break

                await _scoped_event_callback(
                    {
                        "event_type": "verification_failed_retrying",
                        "retry_number": attempt,
                        "max_retries": self.settings.max_verification_retries,
                        "issues": [issue.model_dump(mode="json") for issue in verification.issues],
                        "timestamp": _utc_now().isoformat(),
                    }
                )

                remaining_timeout = deadline - time.perf_counter()
                if remaining_timeout <= 0:
                    raise TimeoutError(
                        f"Investigation exceeded timeout of {self.settings.agent_timeout_sec}s "
                        f"before verification retry {attempt}."
                    )

                correction_prompt = build_correction_prompt(
                    issues=verification.issues,
                    valid_ids=ledger.valid_ids,
                    known_assets=ledger.known_assets,
                )

                retry_result = await asyncio.wait_for(
                    self._agent.run(
                        correction_prompt,
                        deps=deps,
                        message_history=message_history,
                        usage_limits=usage_limits,
                    ),
                    timeout=remaining_timeout,
                )

                retry_usage = retry_result.usage
                total_input_tokens += retry_usage.input_tokens
                total_output_tokens += retry_usage.output_tokens
                if retry_usage.cost is not None:
                    total_provider_cost += float(retry_usage.cost)

                retry_count = attempt
                draft_report = retry_result.output
                message_history = list(retry_result.all_messages())

                verification = verify_report(
                    draft_report,
                    valid_evidence_ids=ledger.valid_ids,
                    known_assets=ledger.known_assets,
                )

                await _scoped_event_callback(
                    {
                        "event_type": "verification_checked",
                        "attempt": attempt,
                        "is_valid": verification.is_valid,
                        "issue_count": len(verification.issues),
                        "issues": [issue.model_dump(mode="json") for issue in verification.issues],
                        "cited_ids": verification.cited_ids,
                        "unused_evidence_ids": verification.unused_evidence_ids,
                        "timestamp": _utc_now().isoformat(),
                    }
                )

        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - started_perf) * 1000.0, 2)
            error_message = str(exc).strip()
            if isinstance(exc, TimeoutError) and not error_message:
                error_message = (
                    f"Investigation timed out after {self.settings.agent_timeout_sec}s."
                )
            await _scoped_event_callback(
                {
                    "event_type": "investigation_failed",
                    "error_type": type(exc).__name__,
                    "error_message": error_message,
                    "latency_ms": elapsed_ms,
                    "timestamp": _utc_now().isoformat(),
                }
            )
            if isinstance(exc, TimeoutError) and not str(exc).strip():
                raise TimeoutError(error_message) from exc
            raise

        quarantined_draft: dict[str, Any] | None = None
        quarantine_reason: str | None = None
        verification_status: VerificationStatus

        if verification.is_valid:
            verification_status = "verified"
            final_report = draft_report
        else:
            verification_status = "quarantined"
            quarantined_draft = draft_report.model_dump(mode="json")
            quarantine_reason = "; ".join(
                f"[{issue.code}] {issue.message}" for issue in verification.issues
            )
            final_report = _build_quarantine_fallback_report(
                incident_id=cleaned_incident_id,
                ledger=ledger,
                verification=verification,
                max_retries=self.settings.max_verification_retries,
            )

        completed_at = _utc_now()
        latency_ms = round((time.perf_counter() - started_perf) * 1000.0, 2)
        estimated_cost = estimate_cost_usd(
            self.model_name,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            provider_cost=total_provider_cost if total_provider_cost > 0 else None,
        )

        result = InvestigationRunResult(
            run_id=resolved_run_id,
            incident_id=cleaned_incident_id,
            report=final_report,
            verification=verification,
            verification_status=verification_status,
            first_pass_valid=first_pass_valid,
            quarantined_draft=quarantined_draft,
            quarantine_reason=quarantine_reason,
            model_name=self.model_name,
            provider=self.provider_name,
            prompt_version=PROMPT_VERSION,
            evidence_map=ledger.to_evidence_map(),
            tool_trace=list(deps.tool_trace),
            tool_calls_count=deps.tool_call_counter,
            retry_count=retry_count,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            estimated_cost_usd=estimated_cost,
            latency_ms=latency_ms,
            started_at=started_at,
            completed_at=completed_at,
        )

        await _scoped_event_callback(
            {
                "event_type": "investigation_completed",
                "verification_status": result.verification_status,
                "report_status": result.report.status,
                "first_pass_valid": result.first_pass_valid,
                "retry_count": result.retry_count,
                "tool_calls_count": result.tool_calls_count,
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "estimated_cost_usd": result.estimated_cost_usd,
                "latency_ms": result.latency_ms,
                "timestamp": completed_at.isoformat(),
            }
        )

        return result
