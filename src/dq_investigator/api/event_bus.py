"""In-memory per-run SSE event bus supporting history replay and live fan-out."""

from __future__ import annotations

import asyncio
import json
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from dq_investigator.storage.store import InvestigationRunDetail

TERMINAL_EVENT_TYPES: frozenset[str] = frozenset(
    {"investigation_completed", "investigation_failed"}
)


@dataclass(frozen=True)
class SSEEvent:
    """A single sequenced Server-Sent Event ready for wire serialization."""

    seq: int
    event_type: str
    data: dict[str, Any]

    def to_sse(self) -> str:
        """Format this event according to the W3C Server-Sent Events wire format."""
        payload = json.dumps(self.data, default=str)
        return f"id: {self.seq}\nevent: {self.event_type}\ndata: {payload}\n\n"


@dataclass
class _RunChannel:
    """Event history buffer and live subscriber queues for a single investigation run."""

    events: list[SSEEvent] = field(default_factory=list)
    subscribers: set[asyncio.Queue[SSEEvent | None]] = field(default_factory=set)
    closed: bool = False


class RunEventBus:
    """Tracks per-run event history so late-joining SSE clients replay past events seamlessly."""

    def __init__(self, *, max_completed_runs: int = 200) -> None:
        self._channels: OrderedDict[str, _RunChannel] = OrderedDict()
        self._max_completed_runs = max(1, max_completed_runs)

    def create_run(self, run_id: str) -> None:
        """Register a new run channel ahead of background execution."""
        if run_id not in self._channels:
            self._channels[run_id] = _RunChannel()

    def has_run(self, run_id: str) -> bool:
        """Return True if the event bus currently holds state for `run_id`."""
        return run_id in self._channels

    def get_events(self, run_id: str) -> list[SSEEvent]:
        """Return a snapshot of buffered events for `run_id`, or an empty list if absent."""
        channel = self._channels.get(run_id)
        return list(channel.events) if channel is not None else []

    def publish(self, run_id: str, event: dict[str, Any]) -> SSEEvent:
        """Append an event to the run's history and fan it out to all active SSE subscribers."""
        channel = self._channels.get(run_id)
        if channel is None:
            channel = _RunChannel()
            self._channels[run_id] = channel

        seq = len(channel.events) + 1
        event_type = str(event.get("event_type") or "message")
        enriched_data = {"seq": seq, **event}
        sse_event = SSEEvent(seq=seq, event_type=event_type, data=enriched_data)
        channel.events.append(sse_event)

        is_terminal = event_type in TERMINAL_EVENT_TYPES
        if is_terminal:
            channel.closed = True

        for queue in list(channel.subscribers):
            queue.put_nowait(sse_event)
            if is_terminal:
                queue.put_nowait(None)

        if is_terminal:
            self._evict_completed_runs()

        return sse_event

    def close_run(self, run_id: str) -> None:
        """Force-close a run channel and wake any lingering subscribers."""
        channel = self._channels.get(run_id)
        if channel is None or channel.closed:
            return
        channel.closed = True
        for queue in list(channel.subscribers):
            queue.put_nowait(None)
        self._evict_completed_runs()

    async def subscribe(
        self,
        run_id: str,
        *,
        keepalive_interval_sec: float = 15.0,
    ) -> AsyncIterator[SSEEvent | None]:
        """Yield buffered past events followed by live events until the run terminates.

        Yields `None` on keepalive timeout intervals so the SSE endpoint can emit a
        comment heartbeat (`: keepalive`) without blocking disconnects.
        """
        channel = self._channels.get(run_id)
        if channel is None:
            raise KeyError(f"No event channel found for run '{run_id}'.")

        # Atomic snapshot + subscriber registration (no await between these lines).
        backlog = list(channel.events)
        already_closed = channel.closed
        queue: asyncio.Queue[SSEEvent | None] | None = None
        if not already_closed:
            queue = asyncio.Queue()
            channel.subscribers.add(queue)

        try:
            for past_event in backlog:
                yield past_event
                if past_event.event_type in TERMINAL_EVENT_TYPES:
                    return

            if already_closed or queue is None:
                return

            while True:
                try:
                    next_event = await asyncio.wait_for(
                        queue.get(),
                        timeout=keepalive_interval_sec,
                    )
                except TimeoutError:
                    yield None
                    continue

                if next_event is None:
                    break
                yield next_event
                if next_event.event_type in TERMINAL_EVENT_TYPES:
                    break
        finally:
            if queue is not None:
                channel.subscribers.discard(queue)
                self._evict_completed_runs()

    def _evict_completed_runs(self) -> None:
        completed_ids = [
            rid
            for rid, ch in self._channels.items()
            if ch.closed and not ch.subscribers
        ]
        excess = len(completed_ids) - self._max_completed_runs
        for rid in completed_ids[: max(0, excess)]:
            self._channels.pop(rid, None)


def build_replay_events_from_run(run: InvestigationRunDetail) -> list[SSEEvent]:
    """Reconstruct ordered SSE replay events from a persisted `InvestigationRunDetail`."""
    raw_events: list[dict[str, Any]] = [
        {
            "event_type": "investigation_started",
            "run_id": run.run_id,
            "incident_id": run.incident_id,
            "model_name": run.model_name,
            "provider": run.provider,
            "prompt_version": run.prompt_version,
            "timestamp": run.created_at.isoformat(),
        }
    ]

    for trace_item in run.tool_trace:
        raw_events.append(
            {
                "run_id": run.run_id,
                "incident_id": run.incident_id,
                **trace_item,
            }
        )

    if run.verification is not None:
        raw_events.append(
            {
                "event_type": "verification_checked",
                "run_id": run.run_id,
                "incident_id": run.incident_id,
                "attempt": run.retry_count,
                "is_valid": run.verification.is_valid,
                "issue_count": len(run.verification.issues),
                "issues": [issue.model_dump(mode="json") for issue in run.verification.issues],
                "cited_ids": run.verification.cited_ids,
                "unused_evidence_ids": run.verification.unused_evidence_ids,
                "timestamp": (run.completed_at or run.created_at).isoformat(),
            }
        )

    if run.status in ("completed", "quarantined"):
        raw_events.append(
            {
                "event_type": "investigation_completed",
                "run_id": run.run_id,
                "incident_id": run.incident_id,
                "run_status": run.status,
                "verification_status": run.verification_status,
                "report_status": run.report.status if run.report is not None else None,
                "first_pass_valid": run.first_pass_valid,
                "retry_count": run.retry_count,
                "tool_calls_count": len(run.tool_trace),
                "input_tokens": run.input_tokens,
                "output_tokens": run.output_tokens,
                "estimated_cost_usd": run.estimated_cost_usd,
                "latency_ms": run.latency_ms,
                "timestamp": (run.completed_at or run.created_at).isoformat(),
            }
        )
    elif run.status == "failed":
        raw_events.append(
            {
                "event_type": "investigation_failed",
                "run_id": run.run_id,
                "incident_id": run.incident_id,
                "error_type": "InvestigationError",
                "error_message": run.error_message or "Investigation failed.",
                "latency_ms": run.latency_ms,
                "timestamp": (run.completed_at or run.created_at).isoformat(),
            }
        )

    return [
        SSEEvent(
            seq=index,
            event_type=str(item.get("event_type") or "message"),
            data={"seq": index, **item},
        )
        for index, item in enumerate(raw_events, start=1)
    ]
