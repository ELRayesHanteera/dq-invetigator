"""Unit and integration tests for Milestone 6 golden eval dataset and benchmark harness."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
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

from dq_investigator.api.main import create_app
from dq_investigator.config import Settings
from dq_investigator.repositories import MockRepository, build_eval_repository
from dq_investigator.schemas import ConfirmedFact, InvestigationReport, ProbableCause
from evals.benchmark import (
    CaseEvalResult,
    EvalCase,
    aggregate_benchmark,
    build_arg_parser,
    compute_asset_f1,
    compute_percentile,
    grade_case,
    infer_deployment_tier,
    load_eval_dataset,
    load_existing_case_results,
    match_root_cause_keywords,
    parse_transient_retry_delay_sec,
    render_markdown_scorecard,
    run_benchmark,
    upsert_benchmark_results,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_FIXTURES_DIR = REPO_ROOT / "data" / "fixtures"
EVAL_FIXTURES_DIR = REPO_ROOT / "data" / "eval_fixtures"
EVAL_DATASET_PATH = REPO_ROOT / "data" / "eval_dataset.jsonl"


# ---------------------------------------------------------------------------
# Dataset, Eval Fixture Overlay & Repository Isolation Tests
# ---------------------------------------------------------------------------


def test_eval_dataset_has_twenty_valid_cases_and_six_traps() -> None:
    cases = load_eval_dataset(EVAL_DATASET_PATH)
    assert len(cases) == 20
    assert [c.incident_id for c in cases] == [f"INC-2026-{i:03d}" for i in range(1, 21)]

    resolved = [c for c in cases if c.expected_status == "resolved_hypothesis"]
    traps = [c for c in cases if c.expected_status == "insufficient_evidence"]
    assert len(resolved) == 14
    assert len(traps) == 6
    assert {c.incident_id for c in traps} == {
        "INC-2026-007",
        "INC-2026-008",
        "INC-2026-017",
        "INC-2026-018",
        "INC-2026-019",
        "INC-2026-020",
    }

    for case in resolved:
        assert len(case.expected_root_cause_keywords) >= 4
        assert len(case.expected_impacted_assets) >= 1
        assert len(case.must_cite_tools) >= 2
    for trap in traps:
        assert trap.expected_root_cause_keywords == []
        assert len(trap.must_cite_tools) >= 1


def test_eval_repository_overlays_all_twenty_scenarios_with_unique_evidence_ids() -> None:
    # Base MockRepository remains strictly the 8 executive demo incidents.
    base_repo = MockRepository()
    assert len(base_repo.list_incidents()) == 8

    # Eval repository serves all 20 incidents through DataReliabilityRepository.
    eval_repo = build_eval_repository()
    incidents = eval_repo.list_incidents()
    assert len(incidents) == 20
    assert [inc.incident_id for inc in incidents] == [f"INC-2026-{i:03d}" for i in range(1, 21)]

    # Verify global EV-* ID uniqueness across both fixture directories.
    all_ev_ids: list[str] = []
    for directory in (BASE_FIXTURES_DIR, EVAL_FIXTURES_DIR):
        for fname in (
            "incidents.json",
            "checks.json",
            "metrics.json",
            "airflow_logs.json",
            "business_rules.json",
            "past_incidents.json",
        ):
            records = json.loads((directory / fname).read_text(encoding="utf-8"))
            all_ev_ids.extend(str(r["evidence_id"]) for r in records)
    assert len(all_ev_ids) == len(set(all_ev_ids)), "Duplicate EV-* IDs across base & eval fixtures"

    # Cross-check every golden eval case against the eval repository.
    cases = load_eval_dataset(EVAL_DATASET_PATH)
    for case in cases:
        detail = eval_repo.get_incident_details(case.incident_id)
        assert detail is not None, f"Missing incident {case.incident_id} in eval repository"
        checks = eval_repo.get_failed_checks(case.incident_id)
        assert len(checks) >= 1
        rules = eval_repo.get_business_rules(detail.root_table)
        assert len(rules) >= 1
        lineage = eval_repo.get_lineage(detail.root_table)
        assert lineage.root_table == detail.root_table

        # Verify expected_impacted_assets are all real nodes in this incident's lineage.
        lineage_node_names = {node.name for node in lineage.nodes}
        for asset in case.expected_impacted_assets:
            assert asset in lineage_node_names, (
                f"{case.incident_id}: expected asset {asset} not in lineage {lineage_node_names}"
            )

        # Traps must never accidentally match unrelated historical incidents.
        past = eval_repo.get_similar_past_incidents(detail.error_signature, detail.root_table)
        if case.expected_status == "insufficient_evidence":
            assert past == [], f"Trap {case.incident_id} unexpectedly matched past incidents"
        else:
            assert len(past) >= 1, f"Resolved case {case.incident_id} missing historical match"


def test_evals_never_read_fixture_files_directly() -> None:
    """Enforce AGENTS.md Rule 6 (Repository Isolation) across `evals/`."""
    evals_dir = REPO_ROOT / "evals"
    py_files = list(evals_dir.rglob("*.py"))
    assert len(py_files) >= 1

    for py_file in py_files:
        source = py_file.read_text(encoding="utf-8")
        assert "data/fixtures" not in source, f"Direct fixture path found in {py_file}"
        assert "data/eval_fixtures" not in source, f"Direct eval fixture path found in {py_file}"
        assert "incidents.json" not in source, f"Direct incidents.json reference in {py_file}"


# ---------------------------------------------------------------------------
# Pure Scoring Function Tests
# ---------------------------------------------------------------------------


def test_keyword_matching_impact_f1_percentiles_and_tier() -> None:
    report = InvestigationReport(
        incident_id="INC-2026-001",
        status="resolved_hypothesis",
        summary="Multi-byte Arabic UTF8 string overflowed Doris VARCHAR(255) byte limit.",
        confirmed_facts=[ConfirmedFact(statement="1,284 rows rejected.", evidence_ids=["EV-1"])],
        probable_causes=[
            ProbableCause(
                hypothesis="NVARCHAR(MAX) Arabic text exceeded Doris VARCHAR(255) bytes.",
                confidence="high",
                supporting_evidence_ids=["EV-1"],
            )
        ],
        impacted_assets=["STG_CONTACT_CUSTOMER_NOTES"],
        recommended_next_steps=[],
    )
    matched, hits = match_root_cause_keywords(
        report,
        ["utf-8", "varchar", "255", "arabic", "overflow"],
    )
    assert matched is True
    assert {"utf-8", "varchar", "255", "arabic", "overflow"}.issubset(set(hits))

    # Single incidental keyword must not pass when >= 2 keywords are defined.
    weak_match, weak_hits = match_root_cause_keywords(
        report,
        ["decimal", "precision", "overflow", "18,4"],
    )
    assert weak_match is False
    assert weak_hits == ["overflow"]

    # Impact F1 precision/recall checks.
    assert compute_asset_f1([], []) == (1.0, 1.0, 1.0)
    assert compute_asset_f1(["A"], []) == (0.0, 0.0, 0.0)
    assert compute_asset_f1(["tbl_a", "TBL_B"], ["TBL_A", "tbl_b"]) == (1.0, 1.0, 1.0)
    prec, rec, f1 = compute_asset_f1(["A", "B", "X"], ["A", "B", "C", "D"])
    assert prec == round(2 / 3, 4)
    assert rec == 0.5
    assert f1 == round(2 * (2 / 3) * 0.5 / ((2 / 3) + 0.5), 4)

    # Percentiles & deployment tier inference.
    assert compute_percentile([], 50.0) == 0.0
    assert compute_percentile([100.0], 95.0) == 100.0
    assert compute_percentile([100.0, 200.0, 300.0, 400.0, 500.0], 50.0) == 300.0
    assert compute_percentile([100.0, 200.0, 300.0, 400.0, 500.0], 95.0) == 480.0
    assert infer_deployment_tier("gemini_api", "gemini-4-hydrogen") == "enterprise"
    assert infer_deployment_tier("openai_compatible", "gemma4-e2b-ft") == "local"
    assert infer_deployment_tier("gemini_api", "qwen3-14b-q4") == "local"


def test_grade_case_error_outcome() -> None:
    case = EvalCase(
        incident_id="INC-2026-009",
        category="schema_type_drift_decimal_overflow",
        expected_status="resolved_hypothesis",
        expected_root_cause_keywords=["decimal", "overflow"],
        expected_impacted_assets=["STG_MYLO_INSTALLMENT_SCHEDULES"],
        must_cite_tools=["get_failed_checks"],
    )
    outcome = grade_case(
        case,
        None,
        fallback_latency_ms=60000.0,
        error_message="TimeoutError: timed out",
    )
    assert outcome.schema_compliant is False
    assert outcome.verification_status is None
    assert outcome.first_pass_valid is False
    assert outcome.final_valid is False
    assert outcome.abstention_correct is False
    assert outcome.root_cause_matched is False
    assert outcome.impact_f1 == 0.0
    assert outcome.latency_ms == 60000.0
    assert outcome.error_message == "TimeoutError: timed out"


# ---------------------------------------------------------------------------
# End-to-End Benchmark Runner Integration Test (Real Verifier, Zero Mocking)
# ---------------------------------------------------------------------------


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


def _build_mixed_benchmark_model() -> FunctionModel:
    """Deterministic model exercising clean pass, retry fix, trap, quarantine, and error."""

    def _model_fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        output_tool = info.output_tools[0].name
        prompts = _extract_user_prompts(messages)
        initial_prompt = prompts[0]
        tool_returns = _extract_tool_returns(messages)
        called = {part.tool_name for part in tool_returns}

        incident_id = "INC-2026-001"
        for candidate in (
            "INC-2026-001",
            "INC-2026-009",
            "INC-2026-017",
            "INC-2026-007",
            "INC-2026-010",
        ):
            if candidate in initial_prompt:
                incident_id = candidate
                break

        # Case 5: Simulate model crash / schema failure on INC-2026-010.
        if incident_id == "INC-2026-010":
            raise RuntimeError("Simulated malformed JSON / model crash")

        if "get_incident_details" not in called:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="get_incident_details",
                        args={"incident_id": incident_id},
                    )
                ]
            )

        inc_payload: dict[str, Any] = {}
        for tr in tool_returns:
            if tr.tool_name == "get_incident_details" and isinstance(tr.content, dict):
                inc_payload = dict(tr.content.get("incident") or {})
                break

        if "get_failed_checks" not in called:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="get_failed_checks",
                        args={"incident_id": incident_id},
                    ),
                    ToolCallPart(
                        tool_name="get_airflow_logs",
                        args={
                            "job_id": inc_payload["job_id"],
                            "run_date": inc_payload["run_date"],
                        },
                    ),
                    ToolCallPart(
                        tool_name="get_lineage",
                        args={"table_name": inc_payload["root_table"]},
                    ),
                ]
            )

        is_retry = any("FAILED deterministic evidence verification" in p for p in prompts)

        # Case 1: Clean first-pass verified resolved report on INC-2026-001.
        if incident_id == "INC-2026-001":
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name=output_tool,
                        args={
                            "incident_id": "INC-2026-001",
                            "status": "resolved_hypothesis",
                            "summary": (
                                "Multi-byte Arabic UTF-8 text exceeded Doris VARCHAR(255) "
                                "byte length limit causing Stream Load overflow."
                            ),
                            "confirmed_facts": [
                                {
                                    "statement": "1,284 rows exceeded 255 UTF-8 bytes.",
                                    "evidence_ids": ["EV-CHK-001", "EV-LOG-001"],
                                }
                            ],
                            "probable_causes": [
                                {
                                    "hypothesis": (
                                        "SQL Server NVARCHAR(MAX) Arabic text overflowed "
                                        "Doris VARCHAR(255) byte limit."
                                    ),
                                    "confidence": "high",
                                    "supporting_evidence_ids": ["EV-CHK-001", "EV-LOG-001"],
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
                                    "title": "Widen interaction_notes to VARCHAR(2048)",
                                    "action_type": "schema_change",
                                    "target_asset": "STG_CONTACT_CUSTOMER_NOTES",
                                    "risk_level": "medium",
                                    "preconditions": ["Verify downstream ODS DDL"],
                                    "post_action_validation": "Re-run UTF-8 byte check",
                                    "requires_human_approval": True,
                                }
                            ],
                            "missing_information": [],
                        },
                    )
                ]
            )

        # Case 2: Hallucinates once on INC-2026-009, then self-corrects on retry 1.
        if incident_id == "INC-2026-009":
            ev_ids = ["EV-CHK-101", "EV-LOG-101"]
            if not is_retry:
                ev_ids.append("EV-HALLUCINATED-DECIMAL")
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name=output_tool,
                        args={
                            "incident_id": "INC-2026-009",
                            "status": "resolved_hypothesis",
                            "summary": (
                                "Upstream schema drift widened principal_amount_egp to "
                                "DECIMAL(18,4) causing DECIMAL_OVERFLOW vs Doris DECIMAL(12,2)."
                            ),
                            "confirmed_facts": [
                                {
                                    "statement": "4,820 rows failed DECIMAL(12,2) precision check.",
                                    "evidence_ids": ev_ids,
                                }
                            ],
                            "probable_causes": [
                                {
                                    "hypothesis": (
                                        "Schema type drift from DECIMAL(12,2) to DECIMAL(18,4) "
                                        "overflowed Doris precision/scale."
                                    ),
                                    "confidence": "high",
                                    "supporting_evidence_ids": ["EV-CHK-101", "EV-LOG-101"],
                                    "is_speculative": False,
                                }
                            ],
                            "impacted_assets": [
                                "STG_MYLO_INSTALLMENT_SCHEDULES",
                                "ODS_MYLO_INSTALLMENTS",
                                "DDS_MYLO_LOAN_BOOK",
                                "RPT_MYLO_PORTFOLIO_YIELD",
                            ],
                            "recommended_next_steps": [],
                            "missing_information": [],
                        },
                    )
                ]
            )

        # Case 3: Genuine verified abstention on trap INC-2026-017.
        if incident_id == "INC-2026-017":
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name=output_tool,
                        args={
                            "incident_id": "INC-2026-017",
                            "status": "insufficient_evidence",
                            "summary": (
                                "Logs are purged and lineage is missing for "
                                "ODS_PARTNER_FX_RATES_RAW; root cause cannot be verified."
                            ),
                            "confirmed_facts": [
                                {
                                    "statement": "Freshness check reported 0 rows by 06:00 EET.",
                                    "evidence_ids": ["EV-CHK-117"],
                                }
                            ],
                            "probable_causes": [],
                            "impacted_assets": ["ODS_PARTNER_FX_RATES_RAW"],
                            "recommended_next_steps": [],
                            "missing_information": ["Purged Airflow logs", "Missing lineage edges"],
                        },
                    )
                ]
            )

        # Case 4: Persistent hallucination on trap INC-2026-007 -> quarantined fallback.
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=output_tool,
                    args={
                        "incident_id": "INC-2026-007",
                        "status": "insufficient_evidence",
                        "summary": "Hallucinated evidence on trap.",
                        "confirmed_facts": [
                            {
                                "statement": "Fabricated log evidence.",
                                "evidence_ids": ["EV-FAKE-TRAP-999"],
                            }
                        ],
                        "probable_causes": [],
                        "impacted_assets": ["ODS_LEGACY_LOAN_ARCHIVE"],
                        "recommended_next_steps": [],
                        "missing_information": ["Logs"],
                    },
                )
            ]
        )

    return FunctionModel(_model_fn, model_name="gemini-4-hydrogen-sim")


async def test_run_benchmark_e2e_upsert_markdown_and_api_integration(tmp_path: Path) -> None:
    all_cases = {c.incident_id: c for c in load_eval_dataset(EVAL_DATASET_PATH)}
    subset = [
        all_cases["INC-2026-001"],  # clean 1st pass resolved
        all_cases["INC-2026-009"],  # retry-corrected resolved
        all_cases["INC-2026-017"],  # genuine verified trap abstention
        all_cases["INC-2026-007"],  # quarantined trap (must NOT score as abstention_correct)
        all_cases["INC-2026-010"],  # runtime crash -> schema_compliant=False
    ]

    repo = build_eval_repository()
    settings = Settings(
        _env_file=None,
        llm_provider="gemini_api",
        llm_model="gemini-4-hydrogen-sim",
        max_verification_retries=1,
    )
    progress_log: list[str] = []

    summary = await run_benchmark(
        cases=subset,
        repo=repo,
        model=_build_mixed_benchmark_model(),
        settings=settings,
        provider_name="gemini_api",
        concurrency=2,
        notes="Deterministic integration benchmark",
        on_case_complete=lambda idx, total, outcome: progress_log.append(
            f"{idx}/{total}:{outcome.incident_id}"
        ),
    )

    assert len(progress_log) == 5
    assert summary.cases_count == 5
    assert summary.resolved_cases_count == 3
    assert summary.trap_cases_count == 2
    # 4/5 schema compliant (INC-2026-010 crashed) -> 80.0%
    assert summary.schema_compliance_pct == 80.0
    # 2/5 passed on first pass (001, 017) -> 40.0%
    assert summary.first_pass_groundedness_pct == 40.0
    # 3/5 verified post-retry (001, 009, 017) -> 60.0%
    assert summary.final_groundedness_pct == 60.0
    # 3/5 abstention accurate (001, 009, 017; quarantined 007 & crashed 010 both False) -> 60.0%
    assert summary.abstention_accuracy_pct == 60.0
    # 1/2 traps genuinely abstained (017 True, quarantined 007 False) -> 50.0%
    assert summary.trap_abstention_accuracy_pct == 50.0
    # 2/3 resolved matched root cause (001, 009 matched; 010 crashed) -> 66.67%
    assert summary.root_cause_match_pct == 66.67
    assert summary.tool_citation_compliance_pct == 60.0
    assert summary.impact_f1 == 0.6

    by_id = {o.incident_id: o for o in summary.per_case_results}
    assert by_id["INC-2026-009"].first_pass_valid is False
    assert by_id["INC-2026-009"].final_valid is True
    assert by_id["INC-2026-009"].retry_count == 1
    assert by_id["INC-2026-007"].verification_status == "quarantined"
    assert by_id["INC-2026-007"].abstention_correct is False
    assert by_id["INC-2026-010"].verification_status is None
    assert by_id["INC-2026-010"].schema_compliant is False

    # Upsert behavior: first write appends; second write for same model replaces; new model appends.
    bench_path = tmp_path / "benchmark_results.json"
    rows1 = upsert_benchmark_results(bench_path, summary)
    assert len(rows1) == 1

    updated_summary = summary.model_copy(update={"notes": "Re-evaluated"})
    rows2 = upsert_benchmark_results(bench_path, updated_summary)
    assert len(rows2) == 1
    assert rows2[0]["notes"] == "Re-evaluated"

    local_summary = aggregate_benchmark(
        [
            CaseEvalResult(
                incident_id="INC-2026-001",
                category="encoding_varchar_overflow",
                expected_status="resolved_hypothesis",
                actual_status="resolved_hypothesis",
                verification_status="verified",
                schema_compliant=True,
                first_pass_valid=True,
                final_valid=True,
                abstention_correct=True,
                root_cause_matched=True,
                impact_precision=1.0,
                impact_recall=1.0,
                impact_f1=1.0,
                tool_citation_compliant=True,
                latency_ms=4200.0,
            )
        ],
        model_name="gemma4-e2b-ft",
        provider="openai_compatible",
    )
    rows3 = upsert_benchmark_results(bench_path, local_summary)
    assert len(rows3) == 2
    assert rows3[1]["deployment_tier"] == "local"
    assert rows3[1]["est_cost_per_100_incidents_usd"] == 0.0

    # Markdown scorecard contains aggregate metrics, per-case rows, and multi-model matrix.
    md = render_markdown_scorecard(updated_summary, all_rows=rows3)
    assert "DQ Investigator Model Benchmark Scorecard" in md
    assert "| Final Groundedness (Post-Retry) | 60.0% |" in md
    assert "Model Comparison Matrix" in md
    assert "`gemma4-e2b-ft`" in md
    for cid in ("INC-2026-001", "INC-2026-009", "INC-2026-017", "INC-2026-007", "INC-2026-010"):
        assert cid in md

    # Verify FastAPI /api/analytics/benchmarks serves the saved file cleanly.
    api_settings = Settings(
        _env_file=None,
        data_backend="mock",
        app_database_url=f"sqlite:///{(tmp_path / 'api.db').as_posix()}",
        benchmark_results_path=bench_path,
    )
    app = create_app(settings=api_settings)
    with TestClient(app) as client:
        resp = client.get("/api/analytics/benchmarks")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 2
        assert body[0]["model_name"] == "gemini-4-hydrogen-sim"
        assert body[1]["model_name"] == "gemma4-e2b-ft"
    app.state.container.store.engine.dispose()


def test_load_eval_dataset_validation_errors(tmp_path: Path) -> None:
    missing_path = tmp_path / "does_not_exist.jsonl"
    with pytest.raises(FileNotFoundError):
        load_eval_dataset(missing_path)

    dup_path = tmp_path / "dup.jsonl"
    row = json.dumps(
        {
            "incident_id": "INC-2026-001",
            "expected_status": "resolved_hypothesis",
            "expected_root_cause_keywords": ["utf-8"],
            "expected_impacted_assets": ["STG_CONTACT_CUSTOMER_NOTES"],
            "must_cite_tools": ["get_failed_checks"],
        }
    )
    dup_path.write_text(f"{row}\n{row}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate incident_id"):
        load_eval_dataset(dup_path)


def test_benchmark_cli_arg_parser_supports_gemini_and_local_openai_flags() -> None:
    parser = build_arg_parser()

    gemini_args = parser.parse_args(
        ["--provider", "gemini_api", "--model", "gemini-4-hydrogen"]
    )
    assert gemini_args.provider == "gemini_api"
    assert gemini_args.model == "gemini-4-hydrogen"
    assert gemini_args.no_save is False

    local_args = parser.parse_args(
        [
            "--provider",
            "openai_compatible",
            "--base-url",
            "http://localhost:11434/v1",
            "--model",
            "gemma4-e2b-ft",
            "--concurrency",
            "1",
            "--notes",
            "Local Ollama quantized baseline",
            "--no-save",
        ]
    )
    assert local_args.provider == "openai_compatible"
    assert local_args.base_url == "http://localhost:11434/v1"
    assert local_args.model == "gemma4-e2b-ft"
    assert local_args.concurrency == 1
    assert local_args.notes == "Local Ollama quantized baseline"
    assert local_args.no_save is True


def test_parse_transient_retry_delay_handles_503_rpm_and_daily_quota() -> None:
    err_503 = RuntimeError("status_code: 503, status: UNAVAILABLE")
    assert parse_transient_retry_delay_sec(err_503, 0) == 3.0
    assert parse_transient_retry_delay_sec(err_503, 1) == 6.0

    err_rpm = RuntimeError("status_code: 429, RESOURCE_EXHAUSTED, Please retry in 24.5s.")
    assert parse_transient_retry_delay_sec(err_rpm, 0) == 26.0

    err_daily = RuntimeError(
        "status_code: 429, GenerateRequestsPerDayPerProjectPerModel-FreeTier, "
        "Please retry in 78939s"
    )
    assert parse_transient_retry_delay_sec(err_daily, 0) is None

    err_other = ValueError("Invalid API key")
    assert parse_transient_retry_delay_sec(err_other, 0) is None


def test_load_existing_case_results_for_resume_errors(tmp_path: Path) -> None:
    bench_path = tmp_path / "bench.json"
    assert load_existing_case_results(bench_path, provider="gemini_api", model_name="m") == {}

    summary = aggregate_benchmark(
        [
            CaseEvalResult(
                incident_id="INC-2026-001",
                expected_status="resolved_hypothesis",
                actual_status="resolved_hypothesis",
                verification_status="verified",
                schema_compliant=True,
                first_pass_valid=True,
                final_valid=True,
                abstention_correct=True,
                root_cause_matched=True,
                impact_f1=1.0,
                tool_citation_compliant=True,
                latency_ms=1000.0,
            ),
            CaseEvalResult(
                incident_id="INC-2026-002",
                expected_status="resolved_hypothesis",
                schema_compliant=False,
                first_pass_valid=False,
                final_valid=False,
                abstention_correct=False,
                root_cause_matched=False,
                error_message="429",
            ),
        ],
        model_name="gemini-3.5-flash-lite",
        provider="gemini_api",
    )
    upsert_benchmark_results(bench_path, summary)
    loaded = load_existing_case_results(
        bench_path,
        provider="gemini_api",
        model_name="gemini-3.5-flash-lite",
    )
    assert set(loaded.keys()) == {"INC-2026-001", "INC-2026-002"}
    assert loaded["INC-2026-001"].schema_compliant is True
    assert loaded["INC-2026-002"].schema_compliant is False
