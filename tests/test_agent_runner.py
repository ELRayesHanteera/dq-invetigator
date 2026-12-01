"""Deterministic tests for ModelFactory, Prompts, InvestigationRunner, and Rich CLI."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIChatModel
from typer.testing import CliRunner

from dq_investigator import cli
from dq_investigator.agent.model_factory import (
    build_model,
    estimate_cost_usd,
    resolve_model_name,
)
from dq_investigator.agent.prompts import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    build_correction_prompt,
    build_user_prompt,
)
from dq_investigator.agent.runner import InvestigationRunner, InvestigationRunResult
from dq_investigator.config import Settings
from dq_investigator.repositories.mock_repo import MockRepository
from dq_investigator.schemas import VerificationIssue
from dq_investigator.verifier import verify_report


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


def _valid_inc001_report_args() -> dict[str, Any]:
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
                "statement": (
                    "Loaded row count for STG_CONTACT_CUSTOMER_NOTES dropped to 0 on 2026-11-30."
                ),
                "evidence_ids": ["EV-MET-001", "EV-CHK-002"],
            },
        ],
        "probable_causes": [
            {
                "hypothesis": (
                    "Upstream SQL Server NVARCHAR(MAX) multi-byte Arabic strings overflowed "
                    "the 255-byte VARCHAR(255) target column in Apache Doris."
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
                    "Confirm downstream ODS_CONTACT_CRM_NOTES column width >= 2048 bytes",
                    "Approve DDL maintenance window with Contact Data owner",
                ],
                "post_action_validation": (
                    "Re-run pre_etl_varchar_utf8_byte_length and confirm 0 rejected rows"
                ),
                "requires_human_approval": True,
            }
        ],
        "missing_information": [],
    }


def _output_tool_name(info: AgentInfo) -> str:
    assert len(info.output_tools) >= 1
    return info.output_tools[0].name


# ---------------------------------------------------------------------------
# Model factory & prompt tests
# ---------------------------------------------------------------------------


def test_build_model_gemini_api_and_openai_compatible() -> None:
    gemini_settings = Settings(
        _env_file=None,
        llm_provider="gemini_api",
        llm_model="gemini-4-hydrogen",
        gemini_api_key="test-key-not-real",
    )
    gemini_model = build_model(gemini_settings)
    assert isinstance(gemini_model, GoogleModel)
    assert resolve_model_name(gemini_model, fallback="unused") == "gemini-4-hydrogen"

    override_model = build_model(gemini_settings, model_name="gemini-4-argon")
    assert isinstance(override_model, GoogleModel)
    assert resolve_model_name(override_model, fallback="unused") == "gemini-4-argon"

    local_settings = Settings(
        _env_file=None,
        llm_provider="openai_compatible",
        llm_model="gemma4-e2b-ft",
        openai_base_url="http://localhost:11434/v1",
        openai_api_key=None,
    )
    local_model = build_model(local_settings)
    assert isinstance(local_model, OpenAIChatModel)
    assert resolve_model_name(local_model, fallback="unused") == "gemma4-e2b-ft"


def test_build_model_vertex_enterprise_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class _StubCloudProvider:
        def __init__(self, *, project: str | None = None, location: str | None = None) -> None:
            captured["project"] = project
            captured["location"] = location

    class _StubGoogleModel:
        def __init__(self, model_name: str, *, provider: Any) -> None:
            self.model_name = model_name
            self.provider = provider

    monkeypatch.setattr(
        "dq_investigator.agent.model_factory.GoogleCloudProvider",
        _StubCloudProvider,
    )
    monkeypatch.setattr(
        "dq_investigator.agent.model_factory.GoogleModel",
        _StubGoogleModel,
    )

    vertex_settings = Settings(
        _env_file=None,
        llm_provider="vertex_enterprise",
        llm_model="gemini-4-neon",
        vertex_project="enterprise-dq-prod",
        vertex_location="europe-west4",
    )
    built = build_model(vertex_settings)
    assert getattr(built, "model_name", None) == "gemini-4-neon"
    assert captured == {"project": "enterprise-dq-prod", "location": "europe-west4"}


def test_build_model_validation_errors_and_cost_estimation() -> None:
    missing_url_settings = Settings(
        _env_file=None,
        llm_provider="openai_compatible",
        llm_model="local-q4",
        openai_base_url=None,
    )
    with pytest.raises(ValueError, match="OPENAI_BASE_URL"):
        build_model(missing_url_settings)

    with pytest.raises(ValueError, match="must not be blank"):
        build_model(
            Settings(_env_file=None, gemini_api_key="test-key"),
            model_name="   ",
        )

    assert estimate_cost_usd("gemini-4-hydrogen", 1_000_000, 1_000_000) == 0.75
    assert estimate_cost_usd("gemini-4-argon-preview", 100_000, 50_000) == 0.375
    assert estimate_cost_usd("gemma4-e2b-local", 100_000, 50_000) == 0.0
    assert (
        estimate_cost_usd("gemini-4-hydrogen", 100, 100, provider_cost=0.0123456) == 0.012346
    )


def test_prompts_avoid_raw_json_schema_and_format_corrections() -> None:
    for forbidden_marker in ("$defs", "additionalProperties", '"properties":', "json_schema"):
        assert forbidden_marker not in SYSTEM_PROMPT

    user_prompt = build_user_prompt("INC-2026-001")
    assert "INC-2026-001" in user_prompt
    assert "get_incident_details" in user_prompt

    correction = build_correction_prompt(
        issues=[
            VerificationIssue(
                code="HALLUCINATED_EVIDENCE_ID",
                message="Hallucinated evidence ID 'EV-FAKE-999'.",
                offending_value="EV-FAKE-999",
            ),
            VerificationIssue(
                code="UNVERIFIED_ASSET",
                message="Unverified impacted asset 'FAKE_RPT'.",
                offending_value="FAKE_RPT",
            ),
        ],
        valid_ids={"EV-INC-2026-001", "EV-CHK-001"},
        known_assets={"STG_CONTACT_CUSTOMER_NOTES", "RPT_CONTACT_CALLCENTER_DAILY"},
    )
    assert "HALLUCINATED_EVIDENCE_ID" in correction
    assert "EV-FAKE-999" in correction
    assert "EV-CHK-001" in correction
    assert "UNVERIFIED_ASSET" in correction
    assert "FAKE_RPT" in correction
    assert "STG_CONTACT_CUSTOMER_NOTES" in correction


# ---------------------------------------------------------------------------
# InvestigationRunner deterministic FunctionModel integration tests
# ---------------------------------------------------------------------------


async def test_runner_clean_first_pass_verification_with_all_tools() -> None:
    repo = MockRepository()
    events: list[dict[str, Any]] = []
    step = {"index": 0}

    tool_sequence: list[tuple[str, dict[str, Any]]] = [
        ("get_incident_details", {"incident_id": "INC-2026-001"}),
        ("get_failed_checks", {"incident_id": "INC-2026-001"}),
        (
            "get_airflow_logs",
            {
                "job_id": "dag_contact_crm_stg_load.load_customer_notes",
                "run_date": "2026-11-30",
            },
        ),
        (
            "get_metric_history",
            {
                "table_name": "STG_CONTACT_CUSTOMER_NOTES",
                "metric_name": "row_count",
                "days": 90,
            },
        ),
        ("get_lineage", {"table_name": "STG_CONTACT_CUSTOMER_NOTES"}),
        ("get_business_rules", {"table_name": "STG_CONTACT_CUSTOMER_NOTES"}),
        (
            "get_similar_past_incidents",
            {
                "error_signature": "DATA_QUALITY_ERROR varchar length beyond limit utf8 arabic",
                "table_name": "STG_CONTACT_CUSTOMER_NOTES",
            },
        ),
    ]

    def scripted_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        idx = step["index"]
        step["index"] += 1
        if idx < len(tool_sequence):
            tool_name, tool_args = tool_sequence[idx]
            return ModelResponse(parts=[ToolCallPart(tool_name=tool_name, args=tool_args)])
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=_output_tool_name(info),
                    args=_valid_inc001_report_args(),
                )
            ]
        )

    settings = Settings(_env_file=None, max_tool_calls=12, max_verification_retries=2)
    runner = InvestigationRunner(
        repo=repo,
        model=FunctionModel(scripted_model, model_name="function-clean-pass"),
        settings=settings,
    )

    result = await runner.run("INC-2026-001", on_event=events.append, run_id="RUN-TEST-001")

    assert result.run_id == "RUN-TEST-001"
    assert result.incident_id == "INC-2026-001"
    assert result.verification_status == "verified"
    assert result.first_pass_valid is True
    assert result.retry_count == 0
    assert result.verification.is_valid is True
    assert result.verification.issues == []
    assert result.quarantined_draft is None
    assert result.quarantine_reason is None
    assert result.prompt_version == PROMPT_VERSION
    assert result.model_name == "function-clean-pass"
    assert result.tool_calls_count == 7
    assert len(result.tool_trace) == 7
    assert result.input_tokens > 0
    assert result.output_tokens > 0
    assert result.latency_ms >= 0.0
    assert {
        "EV-INC-2026-001",
        "EV-CHK-001",
        "EV-CHK-002",
        "EV-LOG-001",
        "EV-MET-001",
        "EV-LIN-STG_CONTACT_CUSTOMER_NOTES",
        "EV-RUL-001",
        "EV-HIS-001",
    } == set(result.evidence_map.keys())

    event_types = [e["event_type"] for e in events]
    assert event_types[0] == "investigation_started"
    assert event_types.count("tool_called") == 7
    assert event_types.count("tool_returned") == 7
    assert event_types.count("verification_checked") == 1
    assert "verification_failed_retrying" not in event_types
    assert event_types[-1] == "investigation_completed"
    assert all(e["run_id"] == "RUN-TEST-001" for e in events)
    assert all(e["incident_id"] == "INC-2026-001" for e in events)


async def test_runner_catches_hallucination_and_self_corrects_on_retry_one() -> None:
    repo = MockRepository()
    events: list[dict[str, Any]] = []
    seen_correction_prompts: list[str] = []
    state = {"phase": 0}

    def self_correcting_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        phase = state["phase"]
        state["phase"] += 1

        if phase == 0:
            return ModelResponse(
                parts=[ToolCallPart("get_incident_details", {"incident_id": "INC-2026-001"})]
            )
        if phase == 1:
            return ModelResponse(
                parts=[ToolCallPart("get_failed_checks", {"incident_id": "INC-2026-001"})]
            )
        if phase == 2:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "get_airflow_logs",
                        {
                            "job_id": "dag_contact_crm_stg_load.load_customer_notes",
                            "run_date": "2026-11-30",
                        },
                    )
                ]
            )
        if phase == 3:
            # First draft intentionally hallucinates an EV ID and an unverified asset.
            bad_draft = _valid_inc001_report_args()
            bad_draft["confirmed_facts"] = [
                {
                    "statement": "1,284 rows failed UTF-8 length check.",
                    "evidence_ids": ["EV-CHK-001", "EV-HALLUCINATED-999"],
                }
            ]
            bad_draft["probable_causes"] = [
                {
                    "hypothesis": "Arabic multi-byte text overflowed VARCHAR(255).",
                    "confidence": "high",
                    "supporting_evidence_ids": ["EV-CHK-001", "EV-LOG-001"],
                    "is_speculative": False,
                }
            ]
            bad_draft["impacted_assets"] = [
                "STG_CONTACT_CUSTOMER_NOTES",
                "RPT_FABRICATED_EXECUTIVE_BOARD",
            ]
            return ModelResponse(
                parts=[ToolCallPart(_output_tool_name(info), bad_draft)]
            )

        # Retry 1: inspect the correction prompt injected by the runner and emit a clean report.
        user_prompts = _extract_user_prompts(messages)
        seen_correction_prompts.append(user_prompts[-1])

        corrected = _valid_inc001_report_args()
        corrected["confirmed_facts"] = [
            {
                "statement": "1,284 rows exceeded the 255-byte UTF-8 limit on interaction_notes.",
                "evidence_ids": ["EV-CHK-001", "EV-LOG-001"],
            }
        ]
        corrected["probable_causes"] = [
            {
                "hypothesis": "Arabic multi-byte text overflowed Doris VARCHAR(255).",
                "confidence": "high",
                "supporting_evidence_ids": ["EV-CHK-001", "EV-LOG-001"],
                "is_speculative": False,
            }
        ]
        corrected["impacted_assets"] = [
            "STG_CONTACT_CUSTOMER_NOTES",
            "RPT_CONTACT_CALLCENTER_DAILY",
        ]
        return ModelResponse(parts=[ToolCallPart(_output_tool_name(info), corrected)])

    settings = Settings(_env_file=None, max_tool_calls=12, max_verification_retries=2)
    runner = InvestigationRunner(
        repo=repo,
        model=FunctionModel(self_correcting_model, model_name="function-self-correct"),
        settings=settings,
    )

    result = await runner.run("INC-2026-001", on_event=events.append)

    assert result.verification_status == "verified"
    assert result.first_pass_valid is False
    assert result.retry_count == 1
    assert result.verification.is_valid is True
    assert result.verification.issues == []
    assert result.quarantined_draft is None
    assert "EV-HALLUCINATED-999" not in result.verification.cited_ids
    assert result.report.impacted_assets == [
        "STG_CONTACT_CUSTOMER_NOTES",
        "RPT_CONTACT_CALLCENTER_DAILY",
    ]

    # Verify the exact verifier feedback was delivered on retry 1.
    assert len(seen_correction_prompts) == 1
    prompt_text = seen_correction_prompts[0]
    assert "HALLUCINATED_EVIDENCE_ID" in prompt_text
    assert "EV-HALLUCINATED-999" in prompt_text
    assert "UNVERIFIED_ASSET" in prompt_text
    assert "RPT_FABRICATED_EXECUTIVE_BOARD" in prompt_text
    assert "EV-CHK-001" in prompt_text
    assert "STG_CONTACT_CUSTOMER_NOTES" in prompt_text

    event_types = [e["event_type"] for e in events]
    assert event_types.count("verification_checked") == 2
    assert event_types.count("verification_failed_retrying") == 1
    assert event_types[-1] == "investigation_completed"


async def test_runner_quarantines_persistent_hallucination_and_emits_safe_fallback() -> None:
    repo = MockRepository()
    events: list[dict[str, Any]] = []
    state = {"phase": 0}

    def stubborn_hallucinator(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        phase = state["phase"]
        state["phase"] += 1

        if phase == 0:
            return ModelResponse(
                parts=[ToolCallPart("get_incident_details", {"incident_id": "INC-2026-001"})]
            )
        if phase == 1:
            return ModelResponse(
                parts=[ToolCallPart("get_failed_checks", {"incident_id": "INC-2026-001"})]
            )

        # Persistently cites a nonexistent EV ID across initial run + all retries.
        bad_report = _valid_inc001_report_args()
        bad_report["confirmed_facts"] = [
            {
                "statement": "Fabricated citation claim.",
                "evidence_ids": ["EV-STUBBORN-404"],
            }
        ]
        bad_report["probable_causes"] = [
            {
                "hypothesis": "Fabricated root cause citation.",
                "confidence": "high",
                "supporting_evidence_ids": ["EV-STUBBORN-404"],
                "is_speculative": False,
            }
        ]
        bad_report["impacted_assets"] = ["STG_CONTACT_CUSTOMER_NOTES"]
        return ModelResponse(parts=[ToolCallPart(_output_tool_name(info), bad_report)])

    settings = Settings(_env_file=None, max_tool_calls=12, max_verification_retries=2)
    runner = InvestigationRunner(
        repo=repo,
        model=FunctionModel(stubborn_hallucinator, model_name="function-hallucinator"),
        settings=settings,
    )

    result = await runner.run("INC-2026-001", on_event=events.append)

    assert result.verification_status == "quarantined"
    assert result.first_pass_valid is False
    assert result.retry_count == 2
    assert result.verification.is_valid is False
    assert [i.code for i in result.verification.issues] == ["HALLUCINATED_EVIDENCE_ID"]
    assert result.verification.issues[0].offending_value == "EV-STUBBORN-404"

    # Safe deterministic fallback invariants.
    assert result.report.status == "insufficient_evidence"
    assert result.report.probable_causes == []
    assert result.report.impacted_assets == []
    assert len(result.report.missing_information) >= 2
    assert len(result.report.recommended_next_steps) == 1
    assert result.report.recommended_next_steps[0].action_type == "manual_investigation"
    assert result.report.recommended_next_steps[0].requires_human_approval is True

    # Confirm the emitted fallback itself passes the real deterministic verifier.
    fallback_verification = verify_report(
        result.report,
        valid_evidence_ids=set(result.evidence_map.keys()),
        known_assets={"STG_CONTACT_CUSTOMER_NOTES", "RPT_CONTACT_CALLCENTER_DAILY"},
    )
    assert fallback_verification.is_valid is True

    # Raw rejected draft and reason are preserved for auditability.
    assert result.quarantined_draft is not None
    assert result.quarantined_draft["confirmed_facts"][0]["evidence_ids"] == ["EV-STUBBORN-404"]
    assert result.quarantine_reason is not None
    assert "EV-STUBBORN-404" in result.quarantine_reason

    event_types = [e["event_type"] for e in events]
    assert event_types.count("verification_checked") == 3
    assert event_types.count("verification_failed_retrying") == 2
    completed_event = events[-1]
    assert completed_event["event_type"] == "investigation_completed"
    assert completed_event["verification_status"] == "quarantined"
    assert completed_event["report_status"] == "insufficient_evidence"


async def test_runner_enforces_tool_budget_cap_gracefully() -> None:
    repo = MockRepository()
    observed_budget_payload: dict[str, Any] = {}
    state = {"phase": 0}

    def over_budget_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        phase = state["phase"]
        state["phase"] += 1

        if phase == 0:
            return ModelResponse(
                parts=[ToolCallPart("get_incident_details", {"incident_id": "INC-2026-007"})]
            )
        if phase == 1:
            return ModelResponse(
                parts=[ToolCallPart("get_failed_checks", {"incident_id": "INC-2026-007"})]
            )
        if phase == 2:
            # 3rd tool call exceeds max_tool_calls=2.
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "get_airflow_logs",
                        {
                            "job_id": "dag_legacy_loan_archive.sync_archive_ods",
                            "run_date": "2026-11-30",
                        },
                    )
                ]
            )

        returns = _extract_tool_returns(messages)
        last_return = returns[-1].content
        if isinstance(last_return, dict):
            observed_budget_payload.update(last_return)

        abstention_report = {
            "incident_id": "INC-2026-007",
            "status": "insufficient_evidence",
            "summary": (
                "Generic ETL check failed with exit code 1, and investigation reached the "
                "tool budget before corroborating logs or lineage could be retrieved."
            ),
            "confirmed_facts": [
                {
                    "statement": "Legacy archive job failed with generic exit code 1.",
                    "evidence_ids": ["EV-INC-2026-007", "EV-CHK-014"],
                }
            ],
            "probable_causes": [
                {
                    "hypothesis": (
                        "Unlogged legacy ETL runtime or infrastructure error aborted sync."
                    ),
                    "confidence": "low",
                    "supporting_evidence_ids": [],
                    "is_speculative": True,
                }
            ],
            "impacted_assets": ["ODS_LEGACY_LOAN_ARCHIVE"],
            "recommended_next_steps": [
                {
                    "action_id": "ACT-1",
                    "title": "Inspect host-level Airflow worker logs for legacy archive task",
                    "action_type": "manual_investigation",
                    "target_asset": "ODS_LEGACY_LOAN_ARCHIVE",
                    "risk_level": "low",
                    "preconditions": ["Verify Airflow log archive bucket retention"],
                    "post_action_validation": "Confirm root failure cause before any retry",
                    "requires_human_approval": True,
                }
            ],
            "missing_information": [
                "Airflow task logs for dag_legacy_loan_archive.sync_archive_ods",
                "Upstream and downstream lineage metadata",
            ],
        }
        return ModelResponse(parts=[ToolCallPart(_output_tool_name(info), abstention_report)])

    settings = Settings(_env_file=None, max_tool_calls=2, max_verification_retries=1)
    runner = InvestigationRunner(
        repo=repo,
        model=FunctionModel(over_budget_model, model_name="function-budget"),
        settings=settings,
    )

    result = await runner.run("INC-2026-007")

    assert observed_budget_payload.get("status") == "budget_exceeded"
    assert observed_budget_payload.get("valid_evidence_ids") == [
        "EV-CHK-014",
        "EV-INC-2026-007",
    ]
    assert result.tool_calls_count == 2
    assert len(result.tool_trace) == 3
    assert result.tool_trace[-1]["budget_exceeded"] is True
    assert result.verification_status == "verified"
    assert result.report.status == "insufficient_evidence"
    assert result.report.probable_causes[0].is_speculative is True


async def test_runner_timeout_emits_investigation_failed_event() -> None:
    repo = MockRepository()
    events: list[dict[str, Any]] = []

    async def slow_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        await asyncio.sleep(0.35)
        return ModelResponse(
            parts=[ToolCallPart(_output_tool_name(info), _valid_inc001_report_args())]
        )

    settings = Settings(_env_file=None).model_copy(update={"agent_timeout_sec": 0})
    runner = InvestigationRunner(
        repo=repo,
        model=FunctionModel(slow_model, model_name="function-slow"),
        settings=settings,
    )

    with pytest.raises(TimeoutError, match="timed out"):
        await runner.run("INC-2026-001", on_event=events.append)

    assert events[0]["event_type"] == "investigation_started"
    assert events[-1]["event_type"] == "investigation_failed"
    assert events[-1]["error_type"] == "TimeoutError"
    assert "timed out" in events[-1]["error_message"]


# ---------------------------------------------------------------------------
# CLI tests (list & investigate)
# ---------------------------------------------------------------------------


def test_cli_list_displays_all_incidents() -> None:
    runner = CliRunner()
    result = runner.invoke(cli.app, ["list"])
    assert result.exit_code == 0
    for idx in range(1, 9):
        assert f"INC-2026-00{idx}" in result.stdout


def test_cli_investigate_rich_and_json_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    def _make_stub_model(*args: Any, **kwargs: Any) -> FunctionModel:
        state = {"phase": 0}

        def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            phase = state["phase"]
            state["phase"] += 1
            if phase == 0:
                return ModelResponse(
                    parts=[ToolCallPart("get_incident_details", {"incident_id": "INC-2026-001"})]
                )
            if phase == 1:
                return ModelResponse(
                    parts=[ToolCallPart("get_failed_checks", {"incident_id": "INC-2026-001"})]
                )
            if phase == 2:
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            "get_airflow_logs",
                            {
                                "job_id": "dag_contact_crm_stg_load.load_customer_notes",
                                "run_date": "2026-11-30",
                            },
                        )
                    ]
                )
            report = _valid_inc001_report_args()
            report["confirmed_facts"] = [
                {
                    "statement": "1,284 rows exceeded the 255-byte UTF-8 limit.",
                    "evidence_ids": ["EV-CHK-001", "EV-LOG-001"],
                }
            ]
            report["probable_causes"] = [
                {
                    "hypothesis": "Multi-byte Arabic text overflowed Doris VARCHAR(255).",
                    "confidence": "high",
                    "supporting_evidence_ids": ["EV-CHK-001", "EV-LOG-001"],
                    "is_speculative": False,
                }
            ]
            report["impacted_assets"] = [
                "STG_CONTACT_CUSTOMER_NOTES",
                "RPT_CONTACT_CALLCENTER_DAILY",
            ]
            return ModelResponse(parts=[ToolCallPart(_output_tool_name(info), report)])

        return FunctionModel(fn, model_name="cli-test-model")

    monkeypatch.setattr(cli, "build_model", _make_stub_model)
    cli_runner = CliRunner()

    # Rich panel rendering
    rich_res = cli_runner.invoke(cli.app, ["investigate", "INC-2026-001"])
    assert rich_res.exit_code == 0, rich_res.stdout
    assert "[VERIFIED]" in rich_res.stdout
    assert "RESOLVED HYPOTHESIS" in rich_res.stdout
    assert "EV-CHK-001" in rich_res.stdout
    assert "[schema_change]" in rich_res.stdout
    assert "HUMAN APPROVAL" in rich_res.stdout

    # JSON rendering mode
    json_res = cli_runner.invoke(cli.app, ["investigate", "INC-2026-001", "--json"])
    assert json_res.exit_code == 0, json_res.stdout
    parsed = InvestigationRunResult.model_validate(json.loads(json_res.stdout))
    assert parsed.verification_status == "verified"
    assert parsed.incident_id == "INC-2026-001"

    # Missing incident and invalid provider exit cleanly with non-zero codes.
    missing_res = cli_runner.invoke(cli.app, ["investigate", "INC-9999-999"])
    assert missing_res.exit_code == 1

    bad_provider_res = cli_runner.invoke(
        cli.app, ["investigate", "INC-2026-001", "--provider", "invalid_provider"]
    )
    assert bad_provider_res.exit_code == 2
