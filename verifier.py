from schemas import ConfirmedFact, InvestigationReport, ProbableCause


def verify_report(
    report: InvestigationReport,
    valid_evidence_ids: set[str],
) -> tuple[bool, list[str]]:
    errors: list[str] = []

    # 1. Gather every evidence ID cited across facts and probable causes
    cited_ids: list[str] = []
    for fact in report.confirmed_facts:
        cited_ids.extend(fact.evidence_ids)
    for cause in report.probable_causes:
        cited_ids.extend(cause.supporting_evidence_ids)

    # 2. Flag any cited ID that doesn't exist in valid_evidence_ids (no duplicates)
    seen_invalid: set[str] = set()
    for evidence_id in cited_ids:
        if evidence_id not in valid_evidence_ids and evidence_id not in seen_invalid:
            seen_invalid.add(evidence_id)
            errors.append(
                f"Hallucinated evidence ID: {evidence_id}, "
                "as it does not exist in the list of valid evidence IDs."
            )

    # 3. Guardrail: can't claim a resolved hypothesis with zero confirmed facts
    if report.status == "resolved_hypothesis" and not report.confirmed_facts:
        errors.append("Status is 'resolved_hypothesis' but confirmed_facts is empty.")

    is_valid = len(errors) == 0
    return is_valid, errors


def test_clean_report_passes() -> None:
    valid_ids = {"ev-1", "ev-2"}
    report = InvestigationReport(
        incident_id="INC-001",
        status="resolved_hypothesis",
        summary="Null spike in transactions.total_amount caused by upstream schema change.",
        confirmed_facts=[
            ConfirmedFact(
                statement="Null rate jumped from 0% to 42% at 08:00 UTC.",
                evidence_ids=["ev-1"],
            )
        ],
        probable_causes=[
            ProbableCause(
                hypothesis="Upstream checkout service stopped sending total_amount.",
                confidence="high",
                supporting_evidence_ids=["ev-1", "ev-2"],
            )
        ],
        impacted_assets=["orders"],
        recommended_next_steps=["Rollback checkout service deploy."],
    )

    is_valid, errors = verify_report(report, valid_ids)
    assert is_valid is True
    assert errors == []


def test_hallucinated_evidence_id_fails() -> None:
    valid_ids = {"ev-1"}
    report = InvestigationReport(
        incident_id="INC-002",
        status="resolved_hypothesis",
        summary="Row count dropped by 50% after nightly ETL.",
        confirmed_facts=[
            ConfirmedFact(
                statement="Row count dropped at 02:00 UTC.",
                evidence_ids=["ev-1"],
            )
        ],
        probable_causes=[
            ProbableCause(
                hypothesis="ETL job timed out mid-batch.",
                confidence="medium",
                supporting_evidence_ids=["ev-999"],
            )
        ],
        impacted_assets=["daily_sales"],
        recommended_next_steps=["Inspect ETL logs."],
    )

    is_valid, errors = verify_report(report, valid_ids)
    assert is_valid is False
    assert errors == [
        "Hallucinated evidence ID: ev-999, "
        "as it does not exist in the list of valid evidence IDs."
    ]


def test_resolved_without_facts_fails() -> None:
    valid_ids = {"ev-1"}
    # Use model_construct to bypass schema validation and test verify_report's guardrail directly
    report = InvestigationReport.model_construct(
        incident_id="INC-003",
        status="resolved_hypothesis",
        summary="Duplicate records appeared in customers table.",
        confirmed_facts=[],
        probable_causes=[
            ProbableCause(
                hypothesis="Retry logic inserted records twice.",
                confidence="low",
                supporting_evidence_ids=["ev-1"],
            )
        ],
        impacted_assets=["customers"],
        recommended_next_steps=["Deduplicate customers table."],
    )

    is_valid, errors = verify_report(report, valid_ids)
    assert is_valid is False
    assert len(errors) == 1


if __name__ == "__main__":
    test_clean_report_passes()
    test_hallucinated_evidence_id_fails()
    test_resolved_without_facts_fails()
    print("All tests passed!")
