"""Deterministic anti-hallucination and policy verification gate for reports."""

from dq_investigator.schemas import (
    InvestigationReport,
    VerificationIssue,
    VerificationResult,
)


def verify_report(
    report: InvestigationReport,
    valid_evidence_ids: set[str],
    known_assets: set[str] | None = None,
) -> VerificationResult:
    """Verify that every evidence citation, asset, and status invariant is grounded.

    Args:
        report: Candidate InvestigationReport produced by the agent.
        valid_evidence_ids: Set of EV-* IDs recorded in the run's EvidenceLedger.
        known_assets: Optional set of table/report names observed in tool outputs.
            When provided (including an empty set), every entry in
            ``report.impacted_assets`` must match an entry in ``known_assets``
            case-insensitively after trimming whitespace.

    Returns:
        VerificationResult containing pass/fail status, structured issues,
        and citation observability metrics.
    """
    issues: list[VerificationIssue] = []

    # 1. Gather every evidence ID cited across confirmed facts and probable causes.
    cited_raw: list[str] = []
    for fact in report.confirmed_facts:
        cited_raw.extend(fact.evidence_ids)
    for cause in report.probable_causes:
        cited_raw.extend(cause.supporting_evidence_ids)

    cited_set = set(cited_raw)
    cited_ids = sorted(cited_set)
    unused_evidence_ids = sorted(valid_evidence_ids - cited_set)

    # 2. Flag any cited ID not present in valid_evidence_ids (deduplicated).
    seen_invalid_ids: set[str] = set()
    for evidence_id in cited_raw:
        if evidence_id not in valid_evidence_ids and evidence_id not in seen_invalid_ids:
            seen_invalid_ids.add(evidence_id)
            issues.append(
                VerificationIssue(
                    code="HALLUCINATED_EVIDENCE_ID",
                    message=(
                        f"Hallucinated evidence ID '{evidence_id}': "
                        "not found in valid evidence recorded for this run."
                    ),
                    offending_value=evidence_id,
                )
            )

    # 3. Guardrails for resolved_hypothesis (also catches model_construct bypasses).
    if report.status == "resolved_hypothesis" and not report.confirmed_facts:
        issues.append(
            VerificationIssue(
                code="EMPTY_CONFIRMED_FACTS",
                message="Status is 'resolved_hypothesis' but confirmed_facts is empty.",
                offending_value=None,
            )
        )

    if report.status == "resolved_hypothesis" and not report.probable_causes:
        issues.append(
            VerificationIssue(
                code="EMPTY_PROBABLE_CAUSES",
                message="Status is 'resolved_hypothesis' but probable_causes is empty.",
                offending_value=None,
            )
        )

    # 4. Verify impacted_assets against known_assets when provided.
    if known_assets is not None:
        normalized_known = {asset.strip().lower() for asset in known_assets if asset.strip()}
        seen_unverified_assets: set[str] = set()
        for asset in report.impacted_assets:
            normalized_asset = asset.strip().lower()
            if (
                normalized_asset not in normalized_known
                and normalized_asset not in seen_unverified_assets
            ):
                seen_unverified_assets.add(normalized_asset)
                issues.append(
                    VerificationIssue(
                        code="UNVERIFIED_ASSET",
                        message=(
                            f"Unverified impacted asset '{asset}': "
                            "not observed in tool outputs or lineage evidence."
                        ),
                        offending_value=asset,
                    )
                )

    return VerificationResult(
        is_valid=len(issues) == 0,
        issues=issues,
        cited_ids=cited_ids,
        unused_evidence_ids=unused_evidence_ids,
    )
