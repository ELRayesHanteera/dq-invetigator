"""Unit and integration tests for Config, MockRepository, EvidenceLedger, and 7 agent tools."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from dq_investigator.config import Settings
from dq_investigator.repositories.base import (
    AirflowLogExcerpt,
    DataReliabilityRepository,
)
from dq_investigator.repositories.mock_repo import MockRepository
from dq_investigator.schemas import (
    ConfirmedFact,
    InvestigationReport,
    ProbableCause,
    RecommendedAction,
)
from dq_investigator.tools.evidence_ledger import EvidenceLedger
from dq_investigator.tools.investigator_tools import (
    AgentDeps,
    get_airflow_logs,
    get_business_rules,
    get_failed_checks,
    get_incident_details,
    get_lineage,
    get_metric_history,
    get_similar_past_incidents,
    register_investigator_tools,
)
from dq_investigator.verifier import verify_report


def _make_ctx(deps: AgentDeps) -> RunContext[AgentDeps]:
    return RunContext(deps=deps, model=TestModel(), usage=RunUsage())


# ---------------------------------------------------------------------------
# Config tests
# ---------------------------------------------------------------------------


def test_settings_defaults_and_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_BACKEND", "doris")
    monkeypatch.setenv("DORIS_PORT", "9030")
    monkeypatch.setenv("LLM_MODEL", "gemini-4-argon")
    monkeypatch.setenv("MAX_TOOL_CALLS", "8")

    settings = Settings(_env_file=None)
    assert settings.data_backend == "doris"
    assert settings.doris_port == 9030
    assert settings.llm_model == "gemini-4-argon"
    assert settings.max_tool_calls == 8
    assert settings.resolved_fixtures_dir.exists()


# ---------------------------------------------------------------------------
# MockRepository tests
# ---------------------------------------------------------------------------


def test_mock_repository_protocol_and_all_eight_scenarios() -> None:
    repo = MockRepository()
    assert isinstance(repo, DataReliabilityRepository)

    all_incidents = repo.list_incidents()
    assert len(all_incidents) == 8
    assert len(repo.list_incidents(status="OPEN")) == 8
    assert repo.list_incidents(status="closed") == []

    # INC-2026-001 details & case-insensitive lookup
    inc1 = repo.get_incident_details("inc-2026-001")
    assert inc1 is not None
    assert inc1.evidence_id == "EV-INC-2026-001"
    assert repo.get_incident_details("INC-DOES-NOT-EXIST") is None

    # INC-2026-002 checks include both failed MAD and passed Soda checks
    inc2_checks = repo.get_failed_checks("INC-2026-002")
    assert [c.status for c in inc2_checks] == ["failed", "failed", "passed"]
    assert {c.evidence_id for c in inc2_checks} == {"EV-CHK-003", "EV-CHK-004", "EV-CHK-005"}

    # Metric history respects days cap and returns empty for INC-2026-007
    gw_7d = repo.get_metric_history("GW_PROD_TRANSACTIONS", "row_count", days=7)
    assert len(gw_7d) == 7
    assert gw_7d[-1].evidence_id == "EV-MET-002"
    assert gw_7d[-1].value == 14200.0
    assert repo.get_metric_history("GW_PROD_TRANSACTIONS", "row_count", days=0) == []
    assert repo.get_metric_history("ODS_LEGACY_LOAN_ARCHIVE", "row_count", days=90) == []

    # Airflow logs ordered by attempt_number; empty for purged INC-2026-007
    inc4_logs = repo.get_airflow_logs("dag_payments_ods_sync.load_doris_ods_payments", "2026-12-01")
    assert [log.attempt_number for log in inc4_logs] == [1, 2]
    assert repo.get_airflow_logs("dag_legacy_loan_archive.sync_archive_ods", "2026-11-30") == []

    # Lineage: cascading 11 downstream for INC-2026-003
    lin3 = repo.get_lineage("STG_CORE_CUSTOMERS")
    assert lin3.lineage_complete is True
    assert len(lin3.downstream_tables) == 11
    assert len(lin3.impacted_reports) == 3

    # INC-2026-005 lineage includes sibling ODS_BALANCES while keeping directed sets exact
    lin5 = repo.get_lineage("ODS_INVOICES")
    node_ids_5 = {n.id for n in lin5.nodes}
    assert "ODS_BALANCES" in node_ids_5
    assert "STG_SETTLEMENT_FILES" in node_ids_5
    assert "ODS_BALANCES" not in lin5.upstream_tables
    assert "DDS_FINANCE_RECON_LEDGER" in lin5.downstream_tables

    # Lineage: INC-2026-007 is incomplete with 0 edges
    lin7 = repo.get_lineage("ODS_LEGACY_LOAN_ARCHIVE")
    assert lin7.lineage_complete is False
    assert lin7.edges == []
    assert len(lin7.nodes) == 1

    # Unknown table lineage returns incomplete empty graph
    lin_unknown = repo.get_lineage("NO_SUCH_TABLE")
    assert lin_unknown.lineage_complete is False
    assert lin_unknown.nodes == []

    # Business rules
    rules1 = repo.get_business_rules("STG_CONTACT_CUSTOMER_NOTES")
    assert len(rules1) == 1
    assert rules1[0].evidence_id == "EV-RUL-001"

    # Past incidents: INC-001..006 match; traps INC-007 and INC-008 return []
    for inc_id, expected_ev in [
        ("INC-2026-001", "EV-HIS-001"),
        ("INC-2026-002", "EV-HIS-002"),
        ("INC-2026-003", "EV-HIS-003"),
        ("INC-2026-004", "EV-HIS-004"),
        ("INC-2026-005", "EV-HIS-005"),
        ("INC-2026-006", "EV-HIS-006"),
    ]:
        detail = repo.get_incident_details(inc_id)
        assert detail is not None
        matches = repo.get_similar_past_incidents(detail.error_signature, detail.root_table)
        assert len(matches) >= 1
        assert matches[0].evidence_id == expected_ev

    # Paraphrased agent search still retrieves EV-HIS-001
    paraphrased = repo.get_similar_past_incidents(
        "Arabic UTF-8 truncation overflow", "STG_CONTACT_CUSTOMER_NOTES"
    )
    assert len(paraphrased) == 1
    assert paraphrased[0].evidence_id == "EV-HIS-001"

    # Mandatory traps must NOT match unrelated past incidents
    for trap_id in ("INC-2026-007", "INC-2026-008"):
        trap = repo.get_incident_details(trap_id)
        assert trap is not None
        assert repo.get_similar_past_incidents(trap.error_signature, trap.root_table) == []


# ---------------------------------------------------------------------------
# EvidenceLedger tests
# ---------------------------------------------------------------------------


def test_evidence_ledger_records_ids_assets_and_prevents_mutation() -> None:
    ledger = EvidenceLedger()
    rows: list[int] = [1, 2, 3]
    raw_payload: dict[str, Any] = {"table": "STG_CONTACT_CUSTOMER_NOTES", "rows": rows}
    item = ledger.record(
        evidence_id="EV-CHK-001",
        tool_name="get_failed_checks",
        title="UTF-8 byte check",
        summary="1,284 rows > 255 bytes",
        payload=raw_payload,
    )
    rows.append(999)
    assert ledger.items["EV-CHK-001"].payload["rows"] == [1, 2, 3]
    assert item.evidence_id == "EV-CHK-001"
    assert ledger.valid_ids == {"EV-CHK-001"}

    ledger.register_assets(["STG_CONTACT_CUSTOMER_NOTES", "  ", "RPT_CONTACT_CALLCENTER_DAILY"])
    assert ledger.known_assets == {"STG_CONTACT_CUSTOMER_NOTES", "RPT_CONTACT_CALLCENTER_DAILY"}

    ev_map = ledger.to_evidence_map()
    assert "EV-CHK-001" in ev_map
    assert ev_map["EV-CHK-001"]["tool_name"] == "get_failed_checks"

    with pytest.raises(ValueError, match="EV-"):
        ledger.record("BAD-ID", "tool", "t", "s", {})


# ---------------------------------------------------------------------------
# Investigator tools + EvidenceLedger + Verifier integration tests
# ---------------------------------------------------------------------------


async def test_all_seven_tools_populate_ledger_events_and_pass_real_verifier() -> None:
    repo = MockRepository()
    events: list[dict[str, Any]] = []

    async def async_callback(event: dict[str, Any]) -> None:
        events.append(event)

    deps = AgentDeps(
        repo=repo,
        ledger=EvidenceLedger(),
        event_callback=async_callback,
        max_tool_calls=12,
    )
    ctx = _make_ctx(deps)

    inc_out = await get_incident_details(ctx, "INC-2026-001")
    chk_out = await get_failed_checks(ctx, "INC-2026-001")
    met_out = await get_metric_history(ctx, "STG_CONTACT_CUSTOMER_NOTES", "row_count", days=90)
    log_out = await get_airflow_logs(
        ctx, "dag_contact_crm_stg_load.load_customer_notes", "2026-11-30"
    )
    lin_out = await get_lineage(ctx, "STG_CONTACT_CUSTOMER_NOTES")
    rul_out = await get_business_rules(ctx, "STG_CONTACT_CUSTOMER_NOTES")
    his_out = await get_similar_past_incidents(
        ctx,
        "DATA_QUALITY_ERROR varchar length beyond limit utf8 arabic",
        "STG_CONTACT_CUSTOMER_NOTES",
    )

    assert inc_out["found"] is True
    assert chk_out["count"] == 2
    assert met_out["evidence_id"] == "EV-MET-001"
    assert met_out["total_points"] == 90
    assert len(met_out["recent_7_days"]) == 7
    assert log_out["count"] == 1
    assert lin_out["lineage_complete"] is True
    assert rul_out["count"] == 1
    assert his_out["count"] == 1

    assert deps.tool_call_counter == 7
    assert len(deps.tool_trace) == 7
    assert [e["event_type"] for e in events].count("tool_called") == 7
    assert [e["event_type"] for e in events].count("tool_returned") == 7

    expected_ids = {
        "EV-INC-2026-001",
        "EV-CHK-001",
        "EV-CHK-002",
        "EV-MET-001",
        "EV-LOG-001",
        "EV-LIN-STG_CONTACT_CUSTOMER_NOTES",
        "EV-RUL-001",
        "EV-HIS-001",
    }
    assert deps.ledger.valid_ids == expected_ids

    # Historical 2025 table must NOT leak into known_assets for today's incident.
    assert "STG_CONTACT_TICKET_COMMENTS" not in deps.ledger.known_assets
    assert {
        "STG_CONTACT_CUSTOMER_NOTES",
        "ODS_CONTACT_CRM_NOTES",
        "DDS_CONTACT_AGENT_PERFORMANCE",
        "RPT_CONTACT_CALLCENTER_DAILY",
    }.issubset(deps.ledger.known_assets)

    # Real deterministic verifier check (never mocked): grounded report passes.
    grounded_report = InvestigationReport(
        incident_id="INC-2026-001",
        status="resolved_hypothesis",
        summary="Arabic UTF-8 multi-byte text overflowed VARCHAR(255) on Doris Stream Load.",
        confirmed_facts=[
            ConfirmedFact(
                statement="1,284 rows exceeded the 255-byte UTF-8 limit on interaction_notes.",
                evidence_ids=["EV-CHK-001", "EV-LOG-001"],
            ),
            ConfirmedFact(
                statement="Row count dropped to 0 on 2026-11-30 vs expected median.",
                evidence_ids=["EV-MET-001", "EV-CHK-002"],
            ),
        ],
        probable_causes=[
            ProbableCause(
                hypothesis="Source NVARCHAR(MAX) Arabic text exceeded Doris VARCHAR(255) bytes.",
                confidence="high",
                supporting_evidence_ids=["EV-CHK-001", "EV-LOG-001", "EV-RUL-001", "EV-HIS-001"],
                is_speculative=False,
            )
        ],
        impacted_assets=[
            "STG_CONTACT_CUSTOMER_NOTES",
            "ODS_CONTACT_CRM_NOTES",
            "DDS_CONTACT_AGENT_PERFORMANCE",
            "RPT_CONTACT_CALLCENTER_DAILY",
        ],
        recommended_next_steps=[
            RecommendedAction(
                action_id="ACT-1",
                title="Widen interaction_notes to VARCHAR(2048)",
                action_type="schema_change",
                target_asset="STG_CONTACT_CUSTOMER_NOTES",
                risk_level="medium",
                preconditions=["Approve DDL migration window"],
                post_action_validation="Re-run pre_etl_varchar_utf8_byte_length with 0 rejections",
            )
        ],
    )
    verification = verify_report(
        grounded_report,
        valid_evidence_ids=deps.ledger.valid_ids,
        known_assets=deps.ledger.known_assets,
    )
    assert verification.is_valid is True
    assert verification.issues == []

    # Claiming a 2025 historical table as an impacted asset MUST be rejected by verify_report.
    bad_asset_report = grounded_report.model_copy(
        update={"impacted_assets": ["STG_CONTACT_CUSTOMER_NOTES", "STG_CONTACT_TICKET_COMMENTS"]}
    )
    bad_result = verify_report(
        bad_asset_report,
        valid_evidence_ids=deps.ledger.valid_ids,
        known_assets=deps.ledger.known_assets,
    )
    assert bad_result.is_valid is False
    assert [issue.code for issue in bad_result.issues] == ["UNVERIFIED_ASSET"]


async def test_tool_budget_cap_enforced_gracefully_with_sync_callback() -> None:
    repo = MockRepository()
    events: list[dict[str, Any]] = []
    deps = AgentDeps(
        repo=repo,
        ledger=EvidenceLedger(),
        event_callback=events.append,
        max_tool_calls=2,
    )
    ctx = _make_ctx(deps)

    res1 = await get_incident_details(ctx, "INC-2026-007")
    res2 = await get_airflow_logs(ctx, "dag_legacy_loan_archive.sync_archive_ods", "2026-11-30")
    res3 = await get_failed_checks(ctx, "INC-2026-007")

    assert res1["found"] is True
    assert res2["count"] == 0
    assert res3["status"] == "budget_exceeded"
    assert res3["valid_evidence_ids"] == ["EV-INC-2026-007"]
    assert deps.tool_call_counter == 2
    assert deps.tool_trace[-1]["budget_exceeded"] is True


async def test_tools_sanitize_pii_before_ledger_and_llm_return() -> None:
    class _PiiInjectingRepo(MockRepository):
        def get_airflow_logs(self, job_id: str, run_date: str) -> list[AirflowLogExcerpt]:
            return [
                AirflowLogExcerpt(
                    evidence_id="EV-LOG-PII",
                    job_id=job_id,
                    incident_id="INC-2026-001",
                    run_date=run_date,
                    task_status="failed",
                    attempt_number=1,
                    error_code="DATA_QUALITY_ERROR",
                    log_excerpt=(
                        "ERROR customer=ali@example.com phone=01012345678 "
                        "nid=29805120101234 card=4111-1111-1111-1111 "
                        "api_key=secret_xyz_123"
                    ),
                )
            ]

    deps = AgentDeps(repo=_PiiInjectingRepo(), ledger=EvidenceLedger())
    ctx = _make_ctx(deps)

    output = await get_airflow_logs(ctx, "dag_any", "2026-11-30")
    excerpt = output["logs"][0]["log_excerpt"]
    ledger_excerpt = deps.ledger.items["EV-LOG-PII"].payload["log_excerpt"]

    for text_val in (excerpt, ledger_excerpt):
        assert "ali@example.com" not in text_val
        assert "01012345678" not in text_val
        assert "29805120101234" not in text_val
        assert "4111-1111-1111-1111" not in text_val
        assert "secret_xyz_123" not in text_val
        assert "[REDACTED_EMAIL]" in text_val
        assert "[REDACTED_PHONE]" in text_val
        assert "[REDACTED_ID]" in text_val
        assert "[REDACTED_PAN]" in text_val
        assert "[REDACTED_SECRET]" in text_val


async def test_register_investigator_tools_with_pydantic_ai_test_model() -> None:
    agent: Agent[AgentDeps, str] = Agent(
        TestModel(call_tools=["get_incident_details"]),
        deps_type=AgentDeps,
    )
    register_investigator_tools(agent)

    deps = AgentDeps(repo=MockRepository(), ledger=EvidenceLedger())
    result = await agent.run("Inspect incident INC-2026-001", deps=deps)
    assert result.output is not None
    assert deps.tool_call_counter == 1
    assert deps.tool_trace[0]["tool_name"] == "get_incident_details"
