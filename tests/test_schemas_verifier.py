"""Unit tests for Milestone 1 schemas, deterministic verifier, and fixture integrity."""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from dq_investigator.schemas import (
    ConfidenceLevel,
    ConfirmedFact,
    EngineerFeedback,
    InvestigationReport,
    ProbableCause,
    RecommendedAction,
    RemediationDecision,
)
from dq_investigator.verifier import verify_report

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "data" / "fixtures"


def _sample_action(**overrides: Any) -> RecommendedAction:
    payload: dict[str, Any] = {
        "action_id": "ACT-1",
        "title": "Widen interaction_notes column to VARCHAR(2048)",
        "action_type": "schema_change",
        "target_asset": "STG_CONTACT_CUSTOMER_NOTES",
        "risk_level": "medium",
        "preconditions": [
            "Confirm downstream ODS_CONTACT_CRM_NOTES column width >= 2048 bytes",
            "Take DDL metadata backup",
        ],
        "post_action_validation": (
            "Re-run pre_etl_varchar_utf8_byte_length and verify 0 rejected rows"
        ),
    }
    payload.update(overrides)
    return RecommendedAction(**payload)


def _sample_resolved_report(**overrides: Any) -> InvestigationReport:
    payload: dict[str, Any] = {
        "incident_id": "INC-2026-001",
        "status": "resolved_hypothesis",
        "summary": "Arabic UTF-8 byte-length overflow crashed Doris Stream Load.",
        "confirmed_facts": [
            ConfirmedFact(
                statement="1,284 rows exceeded the 255-byte limit on interaction_notes.",
                evidence_ids=["EV-CHK-001", "EV-LOG-001"],
            )
        ],
        "probable_causes": [
            ProbableCause(
                hypothesis="Source NVARCHAR(MAX) multi-byte Arabic text overflowed VARCHAR(255).",
                confidence="high",
                supporting_evidence_ids=["EV-CHK-001", "EV-LOG-001", "EV-HIS-001"],
                is_speculative=False,
            )
        ],
        "impacted_assets": [
            "STG_CONTACT_CUSTOMER_NOTES",
            "ODS_CONTACT_CRM_NOTES",
            "RPT_CONTACT_CALLCENTER_DAILY",
        ],
        "recommended_next_steps": [_sample_action()],
    }
    payload.update(overrides)
    return InvestigationReport(**payload)


def _load_fixture(filename: str) -> Any:
    path = FIXTURES_DIR / filename
    assert path.exists(), f"Missing fixture file: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Schema validation tests
# ---------------------------------------------------------------------------


def test_confirmed_fact_requires_evidence_ids_and_non_blank_statement() -> None:
    with pytest.raises(ValidationError):
        ConfirmedFact(statement="Null spike observed.", evidence_ids=[])

    with pytest.raises(ValidationError):
        ConfirmedFact(statement="   ", evidence_ids=["EV-CHK-001"])

    fact = ConfirmedFact(
        statement="  Row count fell to 0 on 2026-11-30.  ",
        evidence_ids=["EV-MET-001"],
    )
    assert fact.statement == "Row count fell to 0 on 2026-11-30."


@pytest.mark.parametrize("confidence", ["low", "medium", "high"])
def test_probable_cause_non_speculative_requires_evidence(
    confidence: ConfidenceLevel,
) -> None:
    with pytest.raises(ValidationError, match="Non-speculative probable causes"):
        ProbableCause(
            hypothesis="Upstream job stalled silently.",
            confidence=confidence,
            supporting_evidence_ids=[],
            is_speculative=False,
        )


def test_probable_cause_speculative_rules_and_high_confidence_guard() -> None:
    # Low and medium speculative hypotheses may have empty supporting_evidence_ids.
    low_spec = ProbableCause(
        hypothesis="Unlogged upstream timeout may have aborted legacy job.",
        confidence="low",
        supporting_evidence_ids=[],
        is_speculative=True,
    )
    assert low_spec.is_speculative is True
    assert low_spec.supporting_evidence_ids == []

    med_spec = ProbableCause(
        hypothesis="Transient warehouse resource contention.",
        confidence="medium",
        supporting_evidence_ids=[],
        is_speculative=True,
    )
    assert med_spec.is_speculative is True

    # High confidence without supporting evidence is forbidden even if speculative.
    with pytest.raises(ValidationError, match="High-confidence probable causes"):
        ProbableCause(
            hypothesis="Definitely a schema change without proof.",
            confidence="high",
            supporting_evidence_ids=[],
            is_speculative=True,
        )


def test_recommended_action_forces_human_approval_true() -> None:
    default_action = _sample_action()
    assert default_action.requires_human_approval is True

    explicit_true = _sample_action(requires_human_approval=True)
    assert explicit_true.requires_human_approval is True

    with pytest.raises(ValidationError, match="requires_human_approval must be True"):
        _sample_action(requires_human_approval=False)

    with pytest.raises(ValidationError):
        _sample_action(action_type="drop_table")


def test_investigation_report_resolved_requires_facts_and_causes() -> None:
    with pytest.raises(ValidationError, match="confirmed_facts"):
        _sample_resolved_report(confirmed_facts=[])

    with pytest.raises(ValidationError, match="probable_causes"):
        _sample_resolved_report(probable_causes=[])

    valid_report = _sample_resolved_report()
    assert valid_report.status == "resolved_hypothesis"
    assert valid_report.missing_information == []


def test_investigation_report_insufficient_evidence_requires_speculative_causes() -> None:
    # Empty probable_causes is valid for insufficient_evidence.
    empty_causes_report = InvestigationReport(
        incident_id="INC-2026-007",
        status="insufficient_evidence",
        summary="Airflow logs are purged and lineage is incomplete; root cause cannot be verified.",
        confirmed_facts=[
            ConfirmedFact(
                statement="Generic ETL check failed with exit_code=1.",
                evidence_ids=["EV-CHK-014"],
            )
        ],
        probable_causes=[],
        impacted_assets=["ODS_LEGACY_LOAN_ARCHIVE"],
        recommended_next_steps=[
            _sample_action(
                action_type="manual_investigation",
                target_asset="ODS_LEGACY_LOAN_ARCHIVE",
                risk_level="low",
            )
        ],
        missing_information=[
            "Purged Airflow logs for dag_legacy_loan_archive.sync_archive_ods",
            "Missing upstream/downstream lineage metadata",
        ],
    )
    assert empty_causes_report.status == "insufficient_evidence"
    assert len(empty_causes_report.missing_information) == 2

    # Speculative probable cause is also valid for insufficient_evidence.
    speculative_report = InvestigationReport(
        incident_id="INC-2026-008",
        status="insufficient_evidence",
        summary="Signals are conflicting and within operational tolerances.",
        confirmed_facts=[],
        probable_causes=[
            ProbableCause(
                hypothesis="Organic campaign mix shift may explain minor null uptick.",
                confidence="low",
                supporting_evidence_ids=[],
                is_speculative=True,
            )
        ],
        impacted_assets=[],
        recommended_next_steps=[],
        missing_information=["Upstream ad-platform referral tag telemetry"],
    )
    assert speculative_report.probable_causes[0].is_speculative is True

    # Non-speculative cause under insufficient_evidence MUST fail validation.
    with pytest.raises(ValidationError, match="is_speculative=True"):
        InvestigationReport(
            incident_id="INC-2026-007",
            status="insufficient_evidence",
            summary="Cannot confirm cause.",
            confirmed_facts=[],
            probable_causes=[
                ProbableCause(
                    hypothesis="Assertive unverified cause.",
                    confidence="medium",
                    supporting_evidence_ids=["EV-CHK-014"],
                    is_speculative=False,
                )
            ],
            impacted_assets=[],
            recommended_next_steps=[],
        )


def test_engineer_feedback_and_remediation_decision_schemas() -> None:
    feedback = EngineerFeedback(
        reviewer_name="Sara El-Masry",
        verdict="accurate",
        corrected_root_cause=None,
        notes="Matched our production diagnosis exactly.",
    )
    assert feedback.verdict == "accurate"

    with pytest.raises(ValidationError):
        EngineerFeedback(reviewer_name="  ", verdict="accurate")

    with pytest.raises(ValidationError):
        EngineerFeedback.model_validate({"reviewer_name": "Sara", "verdict": "unknown"})

    decision = RemediationDecision(
        decision="approved",
        approver_name="Omar Hassan",
        comment="Approved for maintenance window after staging dry-run.",
    )
    assert decision.post_validation_status == "pending"

    with pytest.raises(ValidationError):
        RemediationDecision.model_validate({"decision": "auto_executed", "approver_name": "Omar"})

    with pytest.raises(ValidationError):
        RemediationDecision(decision="rejected", approver_name="")


def test_investigation_report_json_schema_has_no_multi_type_unions() -> None:
    schema = InvestigationReport.model_json_schema()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            if "anyOf" in node:
                non_null_branches = [b for b in node["anyOf"] if b != {"type": "null"}]
                assert len(non_null_branches) <= 1, f"Non-Optional union found: {node}"
            for val in node.values():
                _walk(val)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(schema)


# ---------------------------------------------------------------------------
# Deterministic verifier tests
# ---------------------------------------------------------------------------


def test_verify_clean_report_passes_and_reports_observability() -> None:
    report = _sample_resolved_report()
    valid_ids = {"EV-INC-2026-001", "EV-CHK-001", "EV-LOG-001", "EV-HIS-001", "EV-RUL-001"}
    known_assets = {
        "STG_CONTACT_CUSTOMER_NOTES",
        "ODS_CONTACT_CRM_NOTES",
        "DDS_CONTACT_AGENT_PERFORMANCE",
        "RPT_CONTACT_CALLCENTER_DAILY",
    }

    result = verify_report(report, valid_ids, known_assets=known_assets)

    assert result.is_valid is True
    assert result.issues == []
    assert result.cited_ids == ["EV-CHK-001", "EV-HIS-001", "EV-LOG-001"]
    assert result.unused_evidence_ids == ["EV-INC-2026-001", "EV-RUL-001"]


def test_verify_hallucinated_evidence_id_flagged_and_deduplicated() -> None:
    report = _sample_resolved_report(
        confirmed_facts=[
            ConfirmedFact(
                statement="Fact citing a fabricated ID.",
                evidence_ids=["EV-CHK-001", "EV-FAKE-999"],
            )
        ],
        probable_causes=[
            ProbableCause(
                hypothesis="Cause citing the same fabricated ID plus another.",
                confidence="medium",
                supporting_evidence_ids=["EV-FAKE-999", "EV-LOG-404"],
                is_speculative=False,
            )
        ],
    )
    valid_ids = {"EV-CHK-001"}

    result = verify_report(report, valid_ids)

    assert result.is_valid is False
    assert [issue.code for issue in result.issues] == [
        "HALLUCINATED_EVIDENCE_ID",
        "HALLUCINATED_EVIDENCE_ID",
    ]
    assert [issue.offending_value for issue in result.issues] == [
        "EV-FAKE-999",
        "EV-LOG-404",
    ]
    assert result.cited_ids == ["EV-CHK-001", "EV-FAKE-999", "EV-LOG-404"]
    assert result.unused_evidence_ids == []


def test_verify_resolved_bypass_catches_empty_facts_and_empty_causes() -> None:
    # Bypass Pydantic validators via model_construct to verify deterministic guardrails.
    bypassed_both = InvestigationReport.model_construct(
        incident_id="INC-2026-003",
        status="resolved_hypothesis",
        summary="Claimed resolved without facts or causes.",
        confirmed_facts=[],
        probable_causes=[],
        impacted_assets=[],
        recommended_next_steps=[],
        missing_information=[],
    )

    result = verify_report(bypassed_both, {"EV-INC-2026-003"})

    assert result.is_valid is False
    codes = {issue.code for issue in result.issues}
    assert codes == {"EMPTY_CONFIRMED_FACTS", "EMPTY_PROBABLE_CAUSES"}
    assert result.unused_evidence_ids == ["EV-INC-2026-003"]


def test_verify_known_assets_case_insensitive_and_trimmed() -> None:
    report = _sample_resolved_report(
        impacted_assets=[
            "stg_contact_customer_notes",
            "  ODS_CONTACT_CRM_NOTES  ",
            "Rpt_Contact_Callcenter_Daily",
        ]
    )
    valid_ids = {"EV-CHK-001", "EV-LOG-001", "EV-HIS-001"}
    known_assets = {
        "STG_CONTACT_CUSTOMER_NOTES",
        "ODS_CONTACT_CRM_NOTES",
        "RPT_CONTACT_CALLCENTER_DAILY",
    }

    result = verify_report(report, valid_ids, known_assets=known_assets)

    assert result.is_valid is True
    assert result.issues == []


def test_verify_unverified_assets_flagged_deduplicated_and_empty_known_set() -> None:
    report = _sample_resolved_report(
        impacted_assets=[
            "STG_CONTACT_CUSTOMER_NOTES",
            "HALLUCINATED_TABLE",
            "hallucinated_table",
            "FAKE_REPORT",
        ]
    )
    valid_ids = {"EV-CHK-001", "EV-LOG-001", "EV-HIS-001"}

    # Deduplicates case-insensitively against non-empty known_assets.
    result = verify_report(
        report,
        valid_ids,
        known_assets={"STG_CONTACT_CUSTOMER_NOTES"},
    )
    assert result.is_valid is False
    assert [issue.code for issue in result.issues] == [
        "UNVERIFIED_ASSET",
        "UNVERIFIED_ASSET",
    ]
    assert [issue.offending_value for issue in result.issues] == [
        "HALLUCINATED_TABLE",
        "FAKE_REPORT",
    ]

    # Passing known_assets=set() MUST still flag all claimed impacted assets.
    empty_known_result = verify_report(report, valid_ids, known_assets=set())
    assert empty_known_result.is_valid is False
    assert len(empty_known_result.issues) == 3

    # Passing known_assets=None disables asset check.
    skipped_result = verify_report(report, valid_ids, known_assets=None)
    assert skipped_result.is_valid is True


def test_verify_insufficient_evidence_abstention_report_passes() -> None:
    report = InvestigationReport(
        incident_id="INC-2026-007",
        status="insufficient_evidence",
        summary="Insufficient telemetry: Airflow logs were purged and lineage is missing.",
        confirmed_facts=[],
        probable_causes=[
            ProbableCause(
                hypothesis="Legacy job failed for an unlogged infrastructure or query error.",
                confidence="low",
                supporting_evidence_ids=[],
                is_speculative=True,
            )
        ],
        impacted_assets=[],
        recommended_next_steps=[],
        missing_information=["Airflow task logs", "Lineage graph"],
    )

    result = verify_report(
        report,
        valid_evidence_ids={"EV-INC-2026-007", "EV-CHK-014"},
        known_assets={"ODS_LEGACY_LOAN_ARCHIVE"},
    )
    assert result.is_valid is True
    assert result.issues == []
    assert result.cited_ids == []
    assert result.unused_evidence_ids == ["EV-CHK-014", "EV-INC-2026-007"]


def test_verify_collects_all_simultaneous_violations() -> None:
    report = InvestigationReport.model_construct(
        incident_id="INC-2026-004",
        status="resolved_hypothesis",
        summary="Multiple simultaneous violations.",
        confirmed_facts=[ConfirmedFact(statement="Cited fake ID.", evidence_ids=["EV-NOPE-1"])],
        probable_causes=[],
        impacted_assets=["NON_EXISTENT_REPORT"],
        recommended_next_steps=[],
        missing_information=[],
    )

    result = verify_report(
        report,
        valid_evidence_ids={"EV-CHK-008"},
        known_assets={"DORIS_ODS_PAYMENTS"},
    )

    assert result.is_valid is False
    assert {issue.code for issue in result.issues} == {
        "HALLUCINATED_EVIDENCE_ID",
        "EMPTY_PROBABLE_CAUSES",
        "UNVERIFIED_ASSET",
    }


# ---------------------------------------------------------------------------
# Fixture loader & cross-reference sanity tests
# ---------------------------------------------------------------------------


def test_fixtures_load_all_eight_incidents_with_unique_evidence_ids() -> None:
    incidents: list[dict[str, Any]] = _load_fixture("incidents.json")
    checks: list[dict[str, Any]] = _load_fixture("checks.json")
    metrics: list[dict[str, Any]] = _load_fixture("metrics.json")
    logs: list[dict[str, Any]] = _load_fixture("airflow_logs.json")
    lineage: dict[str, Any] = _load_fixture("lineage.json")
    rules: list[dict[str, Any]] = _load_fixture("business_rules.json")
    past: list[dict[str, Any]] = _load_fixture("past_incidents.json")

    assert len(incidents) == 8
    incident_ids = [inc["incident_id"] for inc in incidents]
    assert incident_ids == [f"INC-2026-00{i}" for i in range(1, 9)]

    # Verify EV-* prefixes and global uniqueness across all fixture collections.
    prefix_checks: list[tuple[list[dict[str, Any]], str]] = [
        (incidents, "EV-INC-"),
        (checks, "EV-CHK-"),
        (metrics, "EV-MET-"),
        (logs, "EV-LOG-"),
        (rules, "EV-RUL-"),
        (past, "EV-HIS-"),
    ]
    all_evidence_ids: list[str] = []
    for records, expected_prefix in prefix_checks:
        assert len(records) > 0
        for rec in records:
            ev_id: str = rec["evidence_id"]
            assert ev_id.startswith(expected_prefix), (
                f"Expected prefix {expected_prefix}, got {ev_id}"
            )
            all_evidence_ids.append(ev_id)

    assert len(all_evidence_ids) == len(set(all_evidence_ids)), (
        "Duplicate evidence_id detected across fixtures"
    )
    assert lineage["evidence_id_prefix"] == "EV-LIN"
    assert len(lineage["nodes"]) > 0
    assert len(lineage["edges"]) > 0


def test_fixtures_cross_references_and_lineage_blast_radius_match() -> None:
    incidents: list[dict[str, Any]] = _load_fixture("incidents.json")
    checks: list[dict[str, Any]] = _load_fixture("checks.json")
    metrics: list[dict[str, Any]] = _load_fixture("metrics.json")
    logs: list[dict[str, Any]] = _load_fixture("airflow_logs.json")
    lineage: dict[str, Any] = _load_fixture("lineage.json")
    rules: list[dict[str, Any]] = _load_fixture("business_rules.json")

    incidents_by_id = {inc["incident_id"]: inc for inc in incidents}
    nodes_by_id = {node["id"]: node for node in lineage["nodes"]}
    rules_by_table = {rule["table_name"] for rule in rules}
    metrics_by_key = {(m["table_name"], m["metric_name"]): m for m in metrics}

    valid_layers = {"SOURCE", "STAGING", "ODS", "DDS", "REPORT"}
    valid_node_statuses = {"healthy", "degraded", "failed"}
    for node in lineage["nodes"]:
        assert node["layer"] in valid_layers
        assert node["status"] in valid_node_statuses

    # Build adjacency list and verify no dangling lineage edges.
    downstream_adj: dict[str, list[str]] = {node_id: [] for node_id in nodes_by_id}
    for edge in lineage["edges"]:
        assert edge["source"] in nodes_by_id, f"Dangling source: {edge['source']}"
        assert edge["target"] in nodes_by_id, f"Dangling target: {edge['target']}"
        downstream_adj[edge["source"]].append(edge["target"])

    # Verify every check references a real incident and lineage table.
    checks_by_incident: dict[str, list[dict[str, Any]]] = {inc_id: [] for inc_id in incidents_by_id}
    for chk in checks:
        assert chk["incident_id"] in incidents_by_id
        assert chk["table_name"] in nodes_by_id
        checks_by_incident[chk["incident_id"]].append(chk)

    # Verify every Airflow log references a matching incident, job_id, and run_date.
    for log in logs:
        inc = incidents_by_id[log["incident_id"]]
        assert log["job_id"] == inc["job_id"]
        assert log["run_date"] == inc["run_date"]

    # Verify every incident has matching lineage node, business rule, checks, metrics,
    # and exact downstream blast radius & impacted reports.
    for inc in incidents:
        root = inc["root_table"]
        assert root in nodes_by_id
        assert root in rules_by_table
        assert len(checks_by_incident[inc["incident_id"]]) >= 1
        assert (root, inc["primary_metric"]) in metrics_by_key

        # BFS downstream from root_table (excluding root itself).
        visited: set[str] = set()
        queue: deque[str] = deque(downstream_adj[root])
        while queue:
            curr = queue.popleft()
            if curr in visited:
                continue
            visited.add(curr)
            queue.extend(downstream_adj[curr])

        degraded_downstream = [nid for nid in visited if nodes_by_id[nid]["status"] != "healthy"]
        impacted_reports = sorted(
            nid for nid in degraded_downstream if nodes_by_id[nid]["layer"] == "REPORT"
        )
        assert inc["blast_radius_count"] == len(degraded_downstream), (
            f"{inc['incident_id']}: expected blast_radius_count={len(degraded_downstream)}, "
            f"got {inc['blast_radius_count']}"
        )
        assert sorted(inc["impacted_reports"]) == impacted_reports, (
            f"{inc['incident_id']}: impacted_reports mismatch"
        )


def test_fixtures_scenario_specific_domain_invariants() -> None:
    incidents = {inc["incident_id"]: inc for inc in _load_fixture("incidents.json")}
    checks: list[dict[str, Any]] = _load_fixture("checks.json")
    metrics = {(m["table_name"], m["metric_name"]): m for m in _load_fixture("metrics.json")}
    logs: list[dict[str, Any]] = _load_fixture("airflow_logs.json")
    lineage: dict[str, Any] = _load_fixture("lineage.json")
    past: list[dict[str, Any]] = _load_fixture("past_incidents.json")

    # INC-2026-002: Silent volume drop on GW_PROD_TRANSACTIONS (Tuesday median 124,000, MAD 4,200).
    inc2_checks = [c for c in checks if c["incident_id"] == "INC-2026-002"]
    assert any(c["check_engine"] == "soda" and c["status"] == "passed" for c in inc2_checks)
    assert any(
        c["check_engine"] == "mad_anomaly_detector" and c["status"] == "failed" for c in inc2_checks
    )
    gw_pts = metrics[("GW_PROD_TRANSACTIONS", "row_count")]["points"]
    assert len(gw_pts) == 90
    assert gw_pts[-1]["weekday"] == "Tuesday"
    assert gw_pts[-1]["expected_median"] == 124000.0
    assert gw_pts[-1]["mad"] == 4200.0
    assert gw_pts[-1]["value"] == 14200.0
    assert gw_pts[-1]["is_anomaly"] is True

    # INC-2026-003: Cascading multi-table outage with exactly 11 downstream failures.
    assert incidents["INC-2026-003"]["blast_radius_count"] == 11

    # INC-2026-004: Duplicate key surge with failed attempt 1 + retried attempt 2 logs.
    inc4_logs = [log for log in logs if log["incident_id"] == "INC-2026-004"]
    assert [log["attempt_number"] for log in inc4_logs] == [1, 2]
    assert inc4_logs[0]["task_status"] == "failed"
    assert inc4_logs[1]["task_status"] == "success"
    dup_pts = metrics[("DORIS_ODS_PAYMENTS", "duplicate_key_count")]["points"]
    assert dup_pts[-1]["value"] == 62410.0

    # INC-2026-005: 4.2M EGP financial mismatch while row counts remain non-anomalous.
    var_pts = metrics[("ODS_INVOICES", "reconciliation_variance_egp")]["points"]
    assert var_pts[-1]["value"] == 4200000.0
    assert metrics[("ODS_INVOICES", "row_count")]["points"][-1]["is_anomaly"] is False
    assert metrics[("ODS_BALANCES", "row_count")]["points"][-1]["is_anomaly"] is False

    # INC-2026-006: False-positive 28th-of-month payroll spike repeated across 3 months.
    payroll_pts = metrics[("DDS_UNIVERSITY_PAYROLL_TXNS", "row_count")]["points"]
    peak_dates = [p["metric_date"] for p in payroll_pts if p["is_anomaly"]]
    assert peak_dates == ["2026-09-28", "2026-10-28", "2026-11-28"]

    # INC-2026-007: Insufficient evidence trap — missing logs, empty metrics, incomplete lineage.
    inc7_logs = [log for log in logs if log["incident_id"] == "INC-2026-007"]
    assert inc7_logs == []
    assert metrics[("ODS_LEGACY_LOAN_ARCHIVE", "row_count")]["points"] == []
    legacy_node = next(n for n in lineage["nodes"] if n["id"] == "ODS_LEGACY_LOAN_ARCHIVE")
    assert legacy_node["lineage_complete"] is False
    legacy_edges = [
        e
        for e in lineage["edges"]
        if e["source"] == "ODS_LEGACY_LOAN_ARCHIVE" or e["target"] == "ODS_LEGACY_LOAN_ARCHIVE"
    ]
    assert legacy_edges == []
    assert not any("ODS_LEGACY_LOAN_ARCHIVE" in p["related_tables"] for p in past)

    # INC-2026-008: Conflicting signals trap — clean logs, non-anomalous null rate, no past match.
    inc8_logs = [log for log in logs if log["incident_id"] == "INC-2026-008"]
    assert len(inc8_logs) == 1
    assert inc8_logs[0]["task_status"] == "success"
    lead_pts = metrics[("DDS_CONTACT_LEAD_SCORING", "null_rate_pct")]["points"]
    assert lead_pts[-1]["value"] == 2.1
    assert lead_pts[-1]["is_anomaly"] is False
    assert not any("DDS_CONTACT_LEAD_SCORING" in p["related_tables"] for p in past)
