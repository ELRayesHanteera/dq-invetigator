"""End-to-end FastAPI, SSE streaming, AuditStore, feedback, approvals, and KPI tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from dq_investigator.agent.runner import InvestigationRunner
from dq_investigator.api.event_bus import RunEventBus
from dq_investigator.api.main import create_app
from dq_investigator.config import LLMProvider, Settings
from dq_investigator.repositories.base import DataReliabilityRepository
from dq_investigator.storage.database import create_app_engine
from dq_investigator.storage.store import AuditStore


def _parse_sse_stream(raw_text: str) -> list[dict[str, Any]]:
    """Parse a raw text/event-stream body into structured `{id, event, data}` frames."""
    frames: list[dict[str, Any]] = []
    normalized = raw_text.replace("\r\n", "\n")
    for block in normalized.split("\n\n"):
        lines = [line for line in block.split("\n") if line.strip() and not line.startswith(":")]
        if not lines:
            continue
        frame_id: str | None = None
        event_name = "message"
        data_lines: list[str] = []
        for line in lines:
            if line.startswith("id:"):
                frame_id = line[3:].strip()
            elif line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            frames.append(
                {
                    "id": frame_id,
                    "event": event_name,
                    "data": json.loads("\n".join(data_lines)),
                }
            )
    return frames


def _extract_user_prompts(messages: list[ModelMessage]) -> list[str]:
    prompts: list[str] = []
    for msg in messages:
        if isinstance(msg, ModelRequest):
            for part in msg.parts:
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    prompts.append(part.content)
    return prompts


def _extract_tool_returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    returns: list[ToolReturnPart] = []
    for msg in messages:
        if isinstance(msg, ModelRequest):
            for part in msg.parts:
                if isinstance(part, ToolReturnPart):
                    returns.append(part)
    return returns


def _valid_inc001_report() -> dict[str, Any]:
    return {
        "incident_id": "INC-2026-001",
        "status": "resolved_hypothesis",
        "summary": (
            "Doris Stream Load failed on STG_CONTACT_CUSTOMER_NOTES because multi-byte Arabic "
            "UTF-8 text in SQL Server NVARCHAR(MAX) exceeded the Doris VARCHAR(255) byte limit."
        ),
        "confirmed_facts": [
            {
                "statement": (
                    "Pre-ETL validation flagged 1,284 rows exceeding the 255-byte UTF-8 limit "
                    "on interaction_notes."
                ),
                "evidence_ids": ["EV-CHK-001", "EV-LOG-001"],
            },
            {
                "statement": "STG_CONTACT_CUSTOMER_NOTES loaded 0 rows on 2026-11-30.",
                "evidence_ids": ["EV-MET-001", "EV-CHK-002"],
            },
        ],
        "probable_causes": [
            {
                "hypothesis": (
                    "Upstream SQL Server NVARCHAR(MAX) Arabic text overflowed the 255-byte "
                    "VARCHAR(255) column in Apache Doris STAGING."
                ),
                "confidence": "high",
                "supporting_evidence_ids": [
                    "EV-CHK-001",
                    "EV-LOG-001",
                    "EV-RUL-001",
                    "EV-HIS-001",
                ],
                "is_speculative": False,
            }
        ],
        "impacted_assets": [
            "STG_CONTACT_CUSTOMER_NOTES",
            "ODS_CONTACT_CRM_NOTES",
            "DDS_CONTACT_AGENT_PERFORMANCE",
            "RPT_CONTACT_CALLCENTER_DAILY",
        ],
        "recommended_next_steps": [
            {
                "action_id": "ACT-1",
                "title": "Widen interaction_notes to VARCHAR(2048) in Doris STAGING and ODS",
                "action_type": "schema_change",
                "target_asset": "STG_CONTACT_CUSTOMER_NOTES",
                "risk_level": "medium",
                "preconditions": [
                    "Confirm downstream ODS_CONTACT_CRM_NOTES width >= 2048 bytes",
                    "Schedule DDL change with Contact Data owner",
                ],
                "post_action_validation": (
                    "Re-run pre_etl_varchar_utf8_byte_length check and confirm 0 rejected rows."
                ),
                "requires_human_approval": True,
            },
            {
                "action_id": "ACT-2",
                "title": "Backfill 2026-11-30 partition for STG_CONTACT_CUSTOMER_NOTES",
                "action_type": "data_backfill",
                "target_asset": "STG_CONTACT_CUSTOMER_NOTES",
                "risk_level": "low",
                "preconditions": ["Complete ACT-1 schema widening first"],
                "post_action_validation": (
                    "Verify row count recovers near ~48,000 and "
                    "RPT_CONTACT_CALLCENTER_DAILY refreshes."
                ),
                "requires_human_approval": True,
            },
        ],
        "missing_information": [],
    }


def _build_inc001_function_model(
    *,
    mode: str = "clean",
    model_name: str = "gemini-4-hydrogen",
    step_delay_sec: float = 0.0,
) -> FunctionModel:
    """Build a deterministic FunctionModel exercising real tools and real verify_report()."""

    async def _model_fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if step_delay_sec > 0:
            await asyncio.sleep(step_delay_sec)

        if mode == "error":
            raise RuntimeError("Simulated upstream LLM outage during investigation.")

        output_tool = info.output_tools[0].name
        prompts = _extract_user_prompts(messages)
        tool_returns = _extract_tool_returns(messages)
        called_names = {part.tool_name for part in tool_returns}

        if "get_incident_details" not in called_names:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="get_incident_details",
                        args={"incident_id": "INC-2026-001"},
                    )
                ]
            )

        if "get_failed_checks" not in called_names:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="get_failed_checks",
                        args={"incident_id": "INC-2026-001"},
                    ),
                    ToolCallPart(
                        tool_name="get_metric_history",
                        args={
                            "table_name": "STG_CONTACT_CUSTOMER_NOTES",
                            "metric_name": "row_count",
                            "days": 90,
                        },
                    ),
                    ToolCallPart(
                        tool_name="get_airflow_logs",
                        args={
                            "job_id": "dag_contact_crm_stg_load.load_customer_notes",
                            "run_date": "2026-11-30",
                        },
                    ),
                    ToolCallPart(
                        tool_name="get_lineage",
                        args={"table_name": "STG_CONTACT_CUSTOMER_NOTES"},
                    ),
                    ToolCallPart(
                        tool_name="get_business_rules",
                        args={"table_name": "STG_CONTACT_CUSTOMER_NOTES"},
                    ),
                    ToolCallPart(
                        tool_name="get_similar_past_incidents",
                        args={
                            "error_signature": (
                                "DATA_QUALITY_ERROR varchar length beyond limit utf8 arabic"
                            ),
                            "table_name": "STG_CONTACT_CUSTOMER_NOTES",
                        },
                    ),
                ]
            )

        is_retry = any(
            "FAILED deterministic evidence verification" in p or "HALLUCINATED_EVIDENCE_ID" in p
            for p in prompts
        )
        report_args = _valid_inc001_report()

        if mode == "retry_then_fix" and not is_retry:
            report_args["confirmed_facts"][0]["evidence_ids"].append("EV-HALLUCINATED-999")
        elif mode == "always_hallucinate":
            report_args["confirmed_facts"][0]["evidence_ids"].append("EV-PERSISTENT-FAKE")

        return ModelResponse(parts=[ToolCallPart(tool_name=output_tool, args=report_args)])

    return FunctionModel(_model_fn, model_name=model_name)


def _make_runner_factory(
    *,
    mode: str = "clean",
    step_delay_sec: float = 0.0,
) -> Any:
    def _factory(
        settings: Settings,
        repo: DataReliabilityRepository,
        model_name: str | None = None,
        provider: LLMProvider | None = None,
    ) -> InvestigationRunner:
        selected_model = (model_name if model_name is not None else settings.llm_model).strip()
        if not selected_model:
            raise ValueError("LLM model name must not be blank.")
        fn_model = _build_inc001_function_model(
            mode=mode,
            model_name=selected_model,
            step_delay_sec=step_delay_sec,
        )
        return InvestigationRunner(
            repo=repo,
            model=fn_model,
            settings=settings,
            provider_name=provider or settings.llm_provider,
        )

    return _factory


def _test_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "data_backend": "mock",
        "app_database_url": f"sqlite:///{(tmp_path / 'audit_test.db').as_posix()}",
        "benchmark_results_path": tmp_path / "benchmark_results.json",
        "llm_provider": "gemini_api",
        "llm_model": "gemini-4-hydrogen",
        "max_verification_retries": 2,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_health_openapi_docs_and_cors(tmp_path: Path) -> None:
    app = create_app(
        settings=_test_settings(tmp_path),
        runner_factory=_make_runner_factory(),
    )
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["data_backend"] == "mock"
        assert body["llm_model"] == "gemini-4-hydrogen"
        assert body["database_ok"] is True
        assert "gemini-4-hydrogen" in body["available_models"]

        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "Swagger UI" in docs.text or "swagger-ui" in docs.text

        openapi = client.get("/openapi.json")
        assert openapi.status_code == 200
        paths = openapi.json()["paths"]
        assert "/api/health" in paths
        assert "/api/incidents" in paths
        assert "/api/incidents/{incident_id}" in paths
        assert "/api/incidents/{incident_id}/investigate" in paths
        assert "/api/investigations/{run_id}/stream" in paths
        assert "/api/investigations/{run_id}" in paths
        assert "/api/investigations/{run_id}/feedback" in paths
        assert "/api/investigations/{run_id}/actions/{action_id}/decision" in paths
        assert "/api/analytics/kpis" in paths
        assert "/api/analytics/audit" in paths
        assert "/api/analytics/benchmarks" in paths

        cors = client.options(
            "/api/incidents",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert cors.status_code == 200
        assert cors.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_list_and_detail_incidents_with_filters(tmp_path: Path) -> None:
    app = create_app(
        settings=_test_settings(tmp_path),
        runner_factory=_make_runner_factory(),
    )
    with TestClient(app) as client:
        all_resp = client.get("/api/incidents")
        assert all_resp.status_code == 200
        items = all_resp.json()
        assert len(items) == 8
        assert items[0]["latest_run_id"] is None
        assert items[0]["latest_investigation_status"] is None

        crit_resp = client.get("/api/incidents", params={"severity": "critical"})
        assert crit_resp.status_code == 200
        crit_items = crit_resp.json()
        assert len(crit_items) == 3
        assert all(i["severity"] == "critical" for i in crit_items)

        stg_resp = client.get("/api/incidents", params={"layer": "STAGING"})
        assert stg_resp.status_code == 200
        stg_items = stg_resp.json()
        assert len(stg_items) == 2
        assert all(i["layer"] == "STAGING" for i in stg_items)

        detail_resp = client.get("/api/incidents/INC-2026-001")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["incident"]["incident_id"] == "INC-2026-001"
        assert len(detail["failed_checks"]) >= 2
        assert detail["lineage"]["root_table"] == "STG_CONTACT_CUSTOMER_NOTES"
        assert len(detail["lineage"]["nodes"]) >= 4
        assert len(detail["metric_history"]) == 90
        assert len(detail["business_rules"]) >= 1
        assert detail["latest_run"] is None

        missing_resp = client.get("/api/incidents/INC-9999-999")
        assert missing_resp.status_code == 404


async def test_live_sse_investigation_persistence_feedback_approvals_and_kpis(
    tmp_path: Path,
) -> None:
    """Full E2E: POST investigate -> live SSE -> GET run -> feedback -> approvals -> KPIs."""
    app = create_app(
        settings=_test_settings(tmp_path),
        runner_factory=_make_runner_factory(mode="clean", step_delay_sec=0.01),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Baseline KPIs before any investigation runs
        kpi_before = (await client.get("/api/analytics/kpis")).json()
        assert kpi_before["active_incidents"] == 8
        assert kpi_before["impacted_reports_count"] >= 6
        assert kpi_before["total_runs"] == 0
        assert kpi_before["verifier_groundedness_pct"] is None
        assert kpi_before["zero_unapproved_prod_actions"] is True
        assert kpi_before["unapproved_prod_actions_count"] == 0

        # 2. Launch async background investigation
        start_resp = await client.post(
            "/api/incidents/INC-2026-001/investigate",
            json={"model_name": "gemini-4-argon"},
        )
        assert start_resp.status_code == 202
        start_body = start_resp.json()
        run_id = start_body["run_id"]
        assert start_body["status"] == "running"
        assert start_body["incident_id"] == "INC-2026-001"
        assert start_body["model_name"] == "gemini-4-argon"

        # 3. Connect to SSE stream and collect live + replayed events until completion
        stream_chunks: list[str] = []
        async with client.stream("GET", f"/api/investigations/{run_id}/stream") as sse_resp:
            assert sse_resp.status_code == 200
            assert "text/event-stream" in sse_resp.headers["content-type"]
            async for chunk in sse_resp.aiter_text():
                stream_chunks.append(chunk)

        frames = _parse_sse_stream("".join(stream_chunks))
        event_names = [f["event"] for f in frames]
        assert event_names[0] == "investigation_started"
        assert "tool_called" in event_names
        assert "tool_returned" in event_names
        assert "verification_checked" in event_names
        assert event_names[-1] == "investigation_completed"

        completed_frame = frames[-1]["data"]
        assert completed_frame["verification_status"] == "verified"
        assert completed_frame["run_status"] == "completed"
        assert completed_frame["first_pass_valid"] is True

        # 4. Immediately fetch persisted run (guaranteed committed before terminal SSE!)
        run_resp = await client.get(f"/api/investigations/{run_id}")
        assert run_resp.status_code == 200
        run_data = run_resp.json()
        assert run_data["status"] == "completed"
        assert run_data["verification_status"] == "verified"
        assert run_data["first_pass_valid"] is True
        assert run_data["model_name"] == "gemini-4-argon"
        assert run_data["retry_count"] == 0
        assert run_data["report"]["status"] == "resolved_hypothesis"
        assert run_data["verification"]["is_valid"] is True
        assert "EV-INC-2026-001" in run_data["evidence_map"]
        assert "EV-CHK-001" in run_data["evidence_map"]
        assert "EV-LOG-001" in run_data["evidence_map"]
        assert "EV-MET-001" in run_data["evidence_map"]
        assert len(run_data["tool_trace"]) == 7
        assert len(run_data["approvals"]) == 2
        assert all(a["decision"] == "pending" for a in run_data["approvals"])
        assert all(a["executed"] is False for a in run_data["approvals"])

        # 5. Late-joining SSE client receives full replayed history cleanly
        late_resp = await client.get(f"/api/investigations/{run_id}/stream")
        assert late_resp.status_code == 200
        late_frames = _parse_sse_stream(late_resp.text)
        assert [f["event"] for f in late_frames] == event_names

        # 6. Incident queue and detail now reflect latest run summary
        queue_items = (await client.get("/api/incidents")).json()
        inc001 = next(item for item in queue_items if item["incident_id"] == "INC-2026-001")
        assert inc001["latest_run_id"] == run_id
        assert inc001["latest_investigation_status"] == "completed"
        assert inc001["latest_report_status"] == "resolved_hypothesis"

        detail_after = (await client.get("/api/incidents/INC-2026-001")).json()
        assert detail_after["latest_run"]["run_id"] == run_id

        # 7. Submit engineer feedback
        fb_resp = await client.post(
            f"/api/investigations/{run_id}/feedback",
            json={
                "reviewer_name": "Marwan Fouad",
                "verdict": "accurate",
                "notes": "Spot-on Arabic UTF-8 byte-length diagnosis.",
            },
        )
        assert fb_resp.status_code == 201
        fb_data = fb_resp.json()
        assert fb_data["run_id"] == run_id
        assert fb_data["verdict"] == "accurate"

        # 8. Record human-in-the-loop approvals (log-only)
        approve_resp = await client.post(
            f"/api/investigations/{run_id}/actions/ACT-1/decision",
            json={
                "decision": "approved",
                "approver_name": "Contact Data Owner",
                "comment": "Approved for 02:00 EET DDL maintenance window.",
            },
        )
        assert approve_resp.status_code == 200
        approve_data = approve_resp.json()
        assert approve_data["action_id"] == "ACT-1"
        assert approve_data["decision"] == "approved"
        assert approve_data["approver_name"] == "Contact Data Owner"
        assert approve_data["executed"] is False

        reject_resp = await client.post(
            f"/api/investigations/{run_id}/actions/ACT-2/decision",
            json={
                "decision": "rejected",
                "approver_name": "Contact Data Owner",
                "comment": "Wait until ACT-1 DDL finishes before backfilling.",
            },
        )
        assert reject_resp.status_code == 200
        assert reject_resp.json()["decision"] == "rejected"

        # Unknown action_id -> 404
        bad_action = await client.post(
            f"/api/investigations/{run_id}/actions/ACT-UNKNOWN/decision",
            json={"decision": "approved", "approver_name": "Reviewer"},
        )
        assert bad_action.status_code == 404

        # 9. Verify persisted feedback & approvals appear on GET /api/investigations/{run_id}
        refreshed_run = (await client.get(f"/api/investigations/{run_id}")).json()
        assert len(refreshed_run["feedback"]) == 1
        assert refreshed_run["feedback"][0]["reviewer_name"] == "Marwan Fouad"
        approvals_by_id = {a["action_id"]: a for a in refreshed_run["approvals"]}
        assert approvals_by_id["ACT-1"]["decision"] == "approved"
        assert approvals_by_id["ACT-2"]["decision"] == "rejected"

        # 10. KPIs update live
        kpi_after = (await client.get("/api/analytics/kpis")).json()
        assert kpi_after["total_runs"] == 1
        assert kpi_after["completed_runs"] == 1
        assert kpi_after["quarantined_runs"] == 0
        assert kpi_after["verifier_groundedness_pct"] == 100.0
        assert kpi_after["first_pass_groundedness_pct"] == 100.0
        assert kpi_after["hallucination_catches_count"] == 0
        assert kpi_after["engineer_acceptance_rate_pct"] == 100.0
        assert kpi_after["approved_actions_count"] == 1
        assert kpi_after["rejected_actions_count"] == 1
        assert kpi_after["pending_actions_count"] == 0
        assert kpi_after["median_investigation_latency_ms"] is not None
        assert kpi_after["zero_unapproved_prod_actions"] is True


async def test_sse_self_correction_retry_and_quarantine_and_failure(tmp_path: Path) -> None:
    """Verify retry SSE events, quarantine fallback persistence, and failure error handling."""
    db_url = f"sqlite:///{(tmp_path / 'shared_audit.db').as_posix()}"
    engine = create_app_engine(db_url)
    shared_store = AuditStore(engine, auto_init=True)
    settings = _test_settings(tmp_path, app_database_url=db_url, max_verification_retries=2)

    # 1. Self-correction retry run (hallucinates once -> verifier catches -> fixed on retry 1)
    retry_app = create_app(
        settings=settings,
        store=shared_store,
        runner_factory=_make_runner_factory(mode="retry_then_fix"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=retry_app), base_url="http://testserver"
    ) as client:
        start = (await client.post("/api/incidents/INC-2026-001/investigate")).json()
        retry_run_id = start["run_id"]
        sse = await client.get(f"/api/investigations/{retry_run_id}/stream")
        frames = _parse_sse_stream(sse.text)
        events = [f["event"] for f in frames]
        assert "verification_failed_retrying" in events
        assert events[-1] == "investigation_completed"

        retry_run = (await client.get(f"/api/investigations/{retry_run_id}")).json()
        assert retry_run["status"] == "completed"
        assert retry_run["first_pass_valid"] is False
        assert retry_run["retry_count"] == 1
        assert retry_run["verification"]["is_valid"] is True

        # Submit partially_accurate feedback
        await client.post(
            f"/api/investigations/{retry_run_id}/feedback",
            json={"reviewer_name": "Eng A", "verdict": "partially_accurate"},
        )

    # 2. Persistent hallucination -> quarantined fallback
    quarantine_app = create_app(
        settings=settings,
        store=shared_store,
        runner_factory=_make_runner_factory(mode="always_hallucinate"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=quarantine_app), base_url="http://testserver"
    ) as client:
        start = (await client.post("/api/incidents/INC-2026-001/investigate")).json()
        quarantine_run_id = start["run_id"]
        sse = await client.get(f"/api/investigations/{quarantine_run_id}/stream")
        frames = _parse_sse_stream(sse.text)
        assert frames[-1]["event"] == "investigation_completed"
        assert frames[-1]["data"]["verification_status"] == "quarantined"
        assert frames[-1]["data"]["run_status"] == "quarantined"

        q_run = (await client.get(f"/api/investigations/{quarantine_run_id}")).json()
        assert q_run["status"] == "quarantined"
        assert q_run["verification_status"] == "quarantined"
        assert q_run["first_pass_valid"] is False
        assert q_run["retry_count"] == 2
        assert q_run["report"]["status"] == "insufficient_evidence"
        assert q_run["quarantined_draft"] is not None
        assert "EV-PERSISTENT-FAKE" in (q_run["quarantine_reason"] or "")
        assert any(a["action_id"] == "ACT-QUARANTINE-1" for a in q_run["approvals"])

        await client.post(
            f"/api/investigations/{quarantine_run_id}/feedback",
            json={"reviewer_name": "Eng B", "verdict": "hallucinated"},
        )

    # 3. Runtime exception -> failed status + investigation_failed SSE event
    error_app = create_app(
        settings=settings,
        store=shared_store,
        runner_factory=_make_runner_factory(mode="error"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=error_app), base_url="http://testserver"
    ) as client:
        start = (await client.post("/api/incidents/INC-2026-001/investigate")).json()
        err_run_id = start["run_id"]
        sse = await client.get(f"/api/investigations/{err_run_id}/stream")
        frames = _parse_sse_stream(sse.text)
        assert frames[-1]["event"] == "investigation_failed"
        assert "Simulated upstream LLM outage" in frames[-1]["data"]["error_message"]

        err_run = (await client.get(f"/api/investigations/{err_run_id}")).json()
        assert err_run["status"] == "failed"
        assert "Simulated upstream LLM outage" in (err_run["error_message"] or "")

        # 4. Verify aggregate KPIs across all 3 runs (1 completed, 1 quarantined, 1 failed)
        kpis = (await client.get("/api/analytics/kpis")).json()
        assert kpis["total_runs"] == 3
        assert kpis["completed_runs"] == 1
        assert kpis["quarantined_runs"] == 1
        assert kpis["failed_runs"] == 1
        # 1 completed / (1 completed + 1 quarantined) = 50.0%
        assert kpis["verifier_groundedness_pct"] == 50.0
        # Both evaluated runs failed first pass -> 0.0% first-pass, 2 hallucination catches
        assert kpis["first_pass_groundedness_pct"] == 0.0
        assert kpis["hallucination_catches_count"] == 2
        # 1 partially_accurate out of 2 feedbacks = 50.0%
        assert kpis["engineer_acceptance_rate_pct"] == 50.0

        # 5. Verify paginated, filterable audit log
        page1 = (
            await client.get("/api/analytics/audit", params={"page": 1, "page_size": 2})
        ).json()
        assert page1["total"] == 3
        assert page1["total_pages"] == 2
        assert len(page1["items"]) == 2

        page2 = (
            await client.get("/api/analytics/audit", params={"page": 2, "page_size": 2})
        ).json()
        assert len(page2["items"]) == 1

        filtered_q = (
            await client.get("/api/analytics/audit", params={"status": "quarantined"})
        ).json()
        assert filtered_q["total"] == 1
        assert filtered_q["items"][0]["run_id"] == quarantine_run_id
        assert filtered_q["items"][0]["latest_verdict"] == "hallucinated"

        filtered_verdict = (
            await client.get("/api/analytics/audit", params={"verdict": "partially_accurate"})
        ).json()
        assert filtered_verdict["total"] == 1
        assert filtered_verdict["items"][0]["run_id"] == retry_run_id

    engine.dispose()


async def test_sse_replays_from_database_after_event_bus_restart(tmp_path: Path) -> None:
    """Historical runs stored in SQLite still replay cleanly over /stream after server restart."""
    db_url = f"sqlite:///{(tmp_path / 'restart_test.db').as_posix()}"
    settings = _test_settings(tmp_path, app_database_url=db_url)

    app_before_restart = create_app(
        settings=settings,
        runner_factory=_make_runner_factory(mode="clean"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_before_restart), base_url="http://testserver"
    ) as client:
        start = (await client.post("/api/incidents/INC-2026-001/investigate")).json()
        run_id = start["run_id"]
        # Wait for stream to complete cleanly
        await client.get(f"/api/investigations/{run_id}/stream")
    app_before_restart.state.container.store.engine.dispose()

    # Simulate fresh process with empty in-memory RunEventBus pointing at the same DB
    app_after_restart = create_app(
        settings=settings,
        event_bus=RunEventBus(),
        runner_factory=_make_runner_factory(mode="clean"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_after_restart), base_url="http://testserver"
    ) as client:
        replay_resp = await client.get(f"/api/investigations/{run_id}/stream")
        assert replay_resp.status_code == 200
        frames = _parse_sse_stream(replay_resp.text)
        events = [f["event"] for f in frames]
        assert events[0] == "investigation_started"
        assert "tool_returned" in events
        assert "verification_checked" in events
        assert events[-1] == "investigation_completed"
    app_after_restart.state.container.store.engine.dispose()


def test_benchmarks_endpoint_and_error_cases(tmp_path: Path) -> None:
    bench_path = tmp_path / "benchmark_results.json"
    app = create_app(
        settings=_test_settings(tmp_path, benchmark_results_path=bench_path),
        runner_factory=_make_runner_factory(),
    )
    with TestClient(app) as client:
        # Missing benchmark_results.json returns empty list cleanly
        empty_resp = client.get("/api/analytics/benchmarks")
        assert empty_resp.status_code == 200
        assert empty_resp.json() == []

        # Write sample benchmark results and verify parsed output
        sample_benchmarks = [
            {
                "model_name": "gemini-4-hydrogen",
                "provider": "gemini_api",
                "final_groundedness_pct": 100.0,
                "abstention_accuracy_pct": 100.0,
                "p50_latency_ms": 2150.0,
            }
        ]
        bench_path.write_text(json.dumps(sample_benchmarks), encoding="utf-8")
        populated_resp = client.get("/api/analytics/benchmarks")
        assert populated_resp.status_code == 200
        assert populated_resp.json() == sample_benchmarks

        # Error cases: missing incident, blank model override, missing run IDs
        assert client.post("/api/incidents/INC-MISSING/investigate").status_code == 404
        assert (
            client.post(
                "/api/incidents/INC-2026-001/investigate",
                json={"model_name": "   "},
            ).status_code
            == 400
        )
        assert client.get("/api/investigations/RUN-DOES-NOT-EXIST").status_code == 404
        assert client.get("/api/investigations/RUN-DOES-NOT-EXIST/stream").status_code == 404
        assert (
            client.post(
                "/api/investigations/RUN-DOES-NOT-EXIST/feedback",
                json={"reviewer_name": "Reviewer", "verdict": "accurate"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/investigations/RUN-DOES-NOT-EXIST/actions/ACT-1/decision",
                json={"decision": "approved", "approver_name": "Reviewer"},
            ).status_code
            == 404
        )


def test_api_and_storage_never_read_fixture_files_directly() -> None:
    """Enforce repository isolation invariant from AGENTS.md."""
    pkg_root = Path(__file__).resolve().parents[1] / "src" / "dq_investigator"
    for subdir in ("api", "storage"):
        for py_file in (pkg_root / subdir).rglob("*.py"):
            source = py_file.read_text(encoding="utf-8")
            assert "data/fixtures" not in source, f"Direct fixture read found in {py_file}"
            assert "incidents.json" not in source, f"Direct fixture reference found in {py_file}"


async def test_event_bus_concurrent_subscribers_and_completed_eviction() -> None:
    """Verify RunEventBus delivers ordered events to concurrent/late subscribers and evicts old."""
    bus = RunEventBus(max_completed_runs=2)
    bus.create_run("RUN-1")
    bus.publish("RUN-1", {"event_type": "investigation_started", "run_id": "RUN-1"})

    received_a: list[str] = []
    received_b: list[str] = []

    async def _consume(target: list[str]) -> None:
        async for evt in bus.subscribe("RUN-1", keepalive_interval_sec=1.0):
            if evt is not None:
                target.append(evt.event_type)

    task_a = asyncio.create_task(_consume(received_a))
    await asyncio.sleep(0)
    bus.publish("RUN-1", {"event_type": "tool_called", "tool_name": "get_incident_details"})

    # Late subscriber B joins mid-run and still sees investigation_started + tool_called + terminal
    task_b = asyncio.create_task(_consume(received_b))
    await asyncio.sleep(0)
    bus.publish("RUN-1", {"event_type": "investigation_completed", "run_id": "RUN-1"})

    await asyncio.gather(task_a, task_b)
    expected = ["investigation_started", "tool_called", "investigation_completed"]
    assert received_a == expected
    assert received_b == expected

    # Publishing two more completed runs evicts RUN-1 because max_completed_runs=2
    for rid in ("RUN-2", "RUN-3"):
        bus.create_run(rid)
        bus.publish(rid, {"event_type": "investigation_completed", "run_id": rid})

    assert not bus.has_run("RUN-1")
    assert bus.has_run("RUN-2")
    assert bus.has_run("RUN-3")
