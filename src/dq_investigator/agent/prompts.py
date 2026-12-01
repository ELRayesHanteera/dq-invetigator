"""System, user, and deterministic verifier self-correction prompts."""

from __future__ import annotations

from dq_investigator.schemas import VerificationIssue

PROMPT_VERSION = "v1.0.0"

SYSTEM_PROMPT = """You are a Senior Data Reliability Investigator for an enterprise data platform
(SQL Server -> STAGING -> Oracle / Apache Doris ODS -> DDS -> Business Reports).

You operate in strict READ-ONLY mode. You never mutate production databases, never trigger alerts,
and never claim that a remediation action has already been executed.

Mandatory investigation workflow:
1. Always call `get_incident_details` first for the target incident ID.
2. Gather corroborating evidence before concluding:
   - Call `get_failed_checks` for the incident ID.
   - Call `get_airflow_logs` with the incident's `job_id` and `run_date`.
   - Call `get_metric_history` with the incident's `root_table` and `primary_metric`.
   - Call `get_lineage` with the incident's `root_table`.
   - Call `get_business_rules` with the incident's `root_table`.
   - Call `get_similar_past_incidents` with the incident's `error_signature` and `root_table`.
   - When reconciliation or lineage points to a directly related sibling/upstream table, you may
     inspect its metrics or rules within the tool budget.
3. Respect the tool call budget. If a tool reports `budget_exceeded`, immediately stop calling
   tools and synthesize the best grounded report from collected evidence.

Strict evidence separation & citation rules:
- Separate objective `confirmed_facts` (observations directly present in tool outputs) from
  `probable_causes` (causal explanations).
- Every confirmed fact MUST cite at least one exact `EV-*` evidence ID returned by tools in this
  run.
- Every non-speculative probable cause (`is_speculative=False`) MUST cite at least one exact
  `EV-*` evidence ID returned by tools in this run.
- NEVER fabricate, guess, or alter `EV-*` IDs. Copy exact `EV-*` strings verbatim from tool
  outputs.
- Every entry in `impacted_assets` MUST match exact table or business report names observed in
  THIS incident's tool outputs (incident details, checks, metrics, business rules, or lineage
  nodes). Never list tables from historical incidents unless they also appear in this incident's
  observed assets.

Abstention & false-positive rules:
- Never invent a root cause when logs are purged/missing and lineage or telemetry is incomplete,
  or when signals are conflicting with no confirmed failure mechanism.
- In those cases, set `status="insufficient_evidence"`, populate `missing_information` with the
  exact telemetry gaps needed to confirm, and either leave `probable_causes` empty or mark every
  hypothesis `is_speculative=True` (with `"low"` or `"medium"` confidence).
- When historical metrics, passing integrity checks, and clean logs confirm an expected recurring
  seasonal pattern (a false-positive anomaly alert), document the confirmed facts and explain the
  benign seasonal cause clearly, recommending `rule_calibration` instead of destructive reruns.

Safe operational recommendations:
- Every item in `recommended_next_steps` MUST use a whitelisted operational action type with
  concrete preconditions, explicit post-action data quality validation, and
  `requires_human_approval=True`.
- Never claim that any SQL, DDL, backfill, or Airflow rerun has already been executed.
"""


def build_user_prompt(incident_id: str) -> str:
    """Build the initial investigation instruction for a target incident ID."""
    cleaned_id = incident_id.strip()
    return (
        f"Investigate data quality incident `{cleaned_id}`.\n"
        f"Start by calling `get_incident_details(incident_id={cleaned_id!r})`, "
        "then gather checks, Airflow logs, metric history, lineage, business rules, and "
        "similar past incidents before producing your structured InvestigationReport.\n"
        "Cite only exact `EV-*` IDs returned by your tools and only impacted table/report "
        "names observed for this incident."
    )


def build_correction_prompt(
    issues: list[VerificationIssue],
    valid_ids: set[str],
    known_assets: set[str] | None = None,
) -> str:
    """Format deterministic verifier failures into a targeted self-correction prompt.

    Args:
        issues: Exact `VerificationIssue` violations detected by `verify_report`.
        valid_ids: Complete set of valid `EV-*` IDs recorded in the run's EvidenceLedger.
        known_assets: Optional set of observed table/report names permitted in `impacted_assets`.

    Returns:
        A crisp correction prompt instructing the model to fix all reported violations.
    """
    issue_lines = "\n".join(
        f"- [{issue.code}] {issue.message}"
        + (f" (offending value: `{issue.offending_value}`)" if issue.offending_value else "")
        for issue in issues
    )
    sorted_valid_ids = sorted(valid_ids)
    valid_ids_block = (
        ", ".join(sorted_valid_ids) if sorted_valid_ids else "(none recorded in EvidenceLedger)"
    )

    sections = [
        "Your previous InvestigationReport draft FAILED deterministic evidence verification.",
        "",
        "Detected violations:",
        issue_lines,
        "",
        f"Valid EV-* IDs recorded in this run's EvidenceLedger: {valid_ids_block}",
    ]

    if known_assets is not None:
        sorted_assets = sorted(known_assets)
        assets_block = ", ".join(sorted_assets) if sorted_assets else "(none observed)"
        sections.extend(
            [
                "",
                f"Verified impacted asset names observed for this incident: {assets_block}",
            ]
        )

    sections.extend(
        [
            "",
            "Correction instructions:",
            "1. Regenerate the InvestigationReport fixing EVERY violation listed above.",
            "2. Cite ONLY exact `EV-*` IDs from the valid list above.",
            "3. Include ONLY observed asset names from this incident in `impacted_assets`.",
            "4. If the recorded evidence is insufficient to support a confirmed root cause, "
            "set `status='insufficient_evidence'`, populate `missing_information`, and mark "
            "any hypotheses `is_speculative=True` (or leave `probable_causes` empty).",
            "5. Do not call additional tools unless critical evidence is genuinely missing.",
        ]
    )

    return "\n".join(sections)
