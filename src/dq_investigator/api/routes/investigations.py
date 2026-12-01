"""Asynchronous investigation launch, SSE live trace streaming, and run retrieval routes."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Body, HTTPException, status
from fastapi.responses import StreamingResponse

from dq_investigator.agent.prompts import PROMPT_VERSION
from dq_investigator.agent.runner import InvestigationRunner
from dq_investigator.api.deps import (
    BackgroundTasksDep,
    EventBusDep,
    RepoDep,
    RunnerFactoryDep,
    SettingsDep,
    StoreDep,
)
from dq_investigator.api.event_bus import (
    TERMINAL_EVENT_TYPES,
    RunEventBus,
    build_replay_events_from_run,
)
from dq_investigator.api.schemas import (
    InvestigationRunDetail,
    StartInvestigationRequest,
    StartInvestigationResponse,
)
from dq_investigator.storage.store import AuditStore

logger = logging.getLogger(__name__)

router = APIRouter(tags=["investigations"])


async def _execute_investigation_run(
    *,
    run_id: str,
    incident_id: str,
    runner: InvestigationRunner,
    store: AuditStore,
    event_bus: RunEventBus,
) -> None:
    """Execute a verified investigation in the background, persisting state before terminal SSE."""
    started_perf = time.perf_counter()
    deferred_terminal_event: dict[str, Any] | None = None

    async def _on_event(event: dict[str, Any]) -> None:
        nonlocal deferred_terminal_event
        event_type = str(event.get("event_type") or "")
        if event_type in TERMINAL_EVENT_TYPES:
            # Defer terminal event until AuditStore commit completes to prevent read races.
            deferred_terminal_event = dict(event)
            return
        event_bus.publish(run_id, event)

    try:
        result = await runner.run(
            incident_id,
            on_event=_on_event,
            run_id=run_id,
        )
        persisted = store.complete_run(result)
        final_event = deferred_terminal_event or {
            "event_type": "investigation_completed",
            "run_id": run_id,
            "incident_id": incident_id,
            "verification_status": result.verification_status,
            "report_status": result.report.status,
            "first_pass_valid": result.first_pass_valid,
            "retry_count": result.retry_count,
            "tool_calls_count": result.tool_calls_count,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "estimated_cost_usd": result.estimated_cost_usd,
            "latency_ms": result.latency_ms,
            "timestamp": result.completed_at.isoformat(),
        }
        final_event["run_status"] = persisted.status
        event_bus.publish(run_id, final_event)
    except asyncio.CancelledError:
        elapsed_ms = round((time.perf_counter() - started_perf) * 1000.0, 2)
        store.fail_run(
            run_id,
            error_message="Investigation cancelled during application shutdown.",
            latency_ms=elapsed_ms,
        )
        event_bus.publish(
            run_id,
            {
                "event_type": "investigation_failed",
                "run_id": run_id,
                "incident_id": incident_id,
                "error_type": "CancelledError",
                "error_message": "Investigation cancelled during application shutdown.",
                "latency_ms": elapsed_ms,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
        raise
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - started_perf) * 1000.0, 2)
        error_msg = str(exc).strip() or type(exc).__name__
        logger.exception("Background investigation %s failed: %s", run_id, error_msg)
        store.fail_run(
            run_id,
            error_message=error_msg,
            latency_ms=elapsed_ms,
        )
        failed_event = deferred_terminal_event or {
            "event_type": "investigation_failed",
            "run_id": run_id,
            "incident_id": incident_id,
            "error_type": type(exc).__name__,
            "error_message": error_msg,
            "latency_ms": elapsed_ms,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        event_bus.publish(run_id, failed_event)


@router.post(
    "/api/incidents/{incident_id}/investigate",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=StartInvestigationResponse,
)
async def start_investigation(
    incident_id: str,
    settings: SettingsDep,
    repo: RepoDep,
    store: StoreDep,
    event_bus: EventBusDep,
    runner_factory: RunnerFactoryDep,
    background_tasks: BackgroundTasksDep,
    payload: Annotated[StartInvestigationRequest | None, Body()] = None,
) -> StartInvestigationResponse:
    """Spawn a background AI investigation run and immediately return its `run_id`."""
    detail = repo.get_incident_details(incident_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident '{incident_id}' not found.",
        )

    requested_model = payload.model_name if payload is not None else None
    requested_provider = payload.provider if payload is not None else None

    try:
        runner = runner_factory(settings, repo, requested_model, requested_provider)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    run_id = f"RUN-{uuid4().hex[:12].upper()}"
    store.create_running_run(
        run_id=run_id,
        incident_id=detail.incident_id,
        model_name=runner.model_name,
        provider=runner.provider_name,
        prompt_version=PROMPT_VERSION,
    )
    event_bus.create_run(run_id)

    task = asyncio.create_task(
        _execute_investigation_run(
            run_id=run_id,
            incident_id=detail.incident_id,
            runner=runner,
            store=store,
            event_bus=event_bus,
        ),
        name=f"investigation-{run_id}",
    )
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)

    return StartInvestigationResponse(
        run_id=run_id,
        incident_id=detail.incident_id,
        status="running",
        model_name=runner.model_name,
        provider=runner.provider_name,
    )


@router.get("/api/investigations/{run_id}/stream")
async def stream_investigation_events(
    run_id: str,
    store: StoreDep,
    event_bus: EventBusDep,
) -> StreamingResponse:
    """Stream Server-Sent Events (past replay + live updates) for an investigation run."""
    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }

    if event_bus.has_run(run_id):

        async def _live_generator() -> AsyncIterator[str]:
            async for item in event_bus.subscribe(run_id):
                if item is None:
                    yield ": keepalive\n\n"
                else:
                    yield item.to_sse()

        return StreamingResponse(
            _live_generator(),
            media_type="text/event-stream",
            headers=headers,
        )

    persisted_run = store.get_run(run_id)
    if persisted_run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation run '{run_id}' not found.",
        )

    replay_events = build_replay_events_from_run(persisted_run)

    async def _replay_generator() -> AsyncIterator[str]:
        for item in replay_events:
            yield item.to_sse()

    return StreamingResponse(
        _replay_generator(),
        media_type="text/event-stream",
        headers=headers,
    )


@router.get("/api/investigations/{run_id}", response_model=InvestigationRunDetail)
def get_investigation_run(
    run_id: str,
    store: StoreDep,
) -> InvestigationRunDetail:
    """Return the persisted investigation run, EV-* evidence_map, feedback, and approvals."""
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation run '{run_id}' not found.",
        )
    return run
