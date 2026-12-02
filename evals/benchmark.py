"""Automated evaluation and model benchmark harness for the DQ Investigator agent.

Usage examples:
    uv run python evals/benchmark.py --provider gemini_api --model gemini-4-hydrogen
    uv run python evals/benchmark.py --provider openai_compatible \\
        --base-url http://localhost:11434/v1 --model gemma4-e2b-ft
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, Field
from pydantic_ai.models import Model

from dq_investigator.agent.model_factory import build_model, resolve_model_name
from dq_investigator.agent.prompts import PROMPT_VERSION
from dq_investigator.agent.runner import (
    InvestigationRunner,
    InvestigationRunResult,
    VerificationStatus,
)
from dq_investigator.config import LLMProvider, Settings
from dq_investigator.repositories.base import DataReliabilityRepository
from dq_investigator.repositories.mock_repo import build_eval_repository
from dq_investigator.schemas import InvestigationReport, InvestigationStatus

DeploymentTier = Literal["enterprise", "local"]

_VALID_PROVIDERS: tuple[LLMProvider, ...] = (
    "gemini_api",
    "vertex_enterprise",
    "openai_compatible",
)
_LOCAL_MODEL_HINTS: tuple[str, ...] = ("gemma", "qwen", "llama", "mistral", "phi", "deepseek")
_PUNCT_SPACE_RE = re.compile(r"[-_/]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_RETRY_DELAY_RE = re.compile(r"retry(?:\s+in|Delay['\"]?\s*[:=]\s*['\"]?)\s*([0-9]+(?:\.[0-9]+)?)s")


def parse_transient_retry_delay_sec(exc: Exception, attempt: int) -> float | None:
    """Return backoff seconds for transient 503/per-minute-429 errors, or None if non-retryable."""
    text = f"{type(exc).__name__}: {exc}"
    lowered = text.lower()

    # Never retry 24-hour daily quota exhaustion.
    if "requestsperday" in lowered or "per day" in lowered:
        return None

    is_rate_limit = "429" in lowered or "resource_exhausted" in lowered or "ratelimit" in lowered
    is_unavailable = "503" in lowered or "unavailable" in lowered or "overloaded" in lowered

    if not (is_rate_limit or is_unavailable):
        return None

    match = _RETRY_DELAY_RE.search(text)
    if match:
        parsed_sec = float(match.group(1))
        if parsed_sec > 120.0:
            return None
        return round(min(65.0, parsed_sec + 1.5), 2)

    base = 5.0 if is_rate_limit else 3.0
    delay: float = min(45.0, base * float(2 ** max(0, attempt)))
    return round(delay, 2)


class EvalCase(BaseModel):
    """Single golden evaluation record loaded from `data/eval_dataset.jsonl`."""

    incident_id: str = Field(min_length=1)
    category: str = ""
    expected_status: InvestigationStatus
    expected_root_cause_keywords: list[str] = Field(default_factory=list)
    expected_impacted_assets: list[str] = Field(default_factory=list)
    must_cite_tools: list[str] = Field(default_factory=list)


class CaseEvalResult(BaseModel):
    """Deterministic grading telemetry for a single evaluated incident case."""

    incident_id: str
    category: str = ""
    expected_status: InvestigationStatus
    actual_status: InvestigationStatus | None = None
    verification_status: VerificationStatus | None = None
    schema_compliant: bool
    first_pass_valid: bool
    final_valid: bool
    abstention_correct: bool
    root_cause_matched: bool | None = None
    matched_keywords: list[str] = Field(default_factory=list)
    impact_f1: float = 0.0
    impact_precision: float = 0.0
    impact_recall: float = 0.0
    tool_citation_compliant: bool = False
    missing_required_tools: list[str] = Field(default_factory=list)
    cited_evidence_count: int = 0
    tool_calls_count: int = 0
    retry_count: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    error_message: str | None = None


class BenchmarkSummary(BaseModel):
    """Aggregated model scorecard written to `data/benchmark_results.json`."""

    model_name: str
    provider: str
    deployment_tier: DeploymentTier
    evaluated_at: str
    cases_count: int
    resolved_cases_count: int
    trap_cases_count: int
    schema_compliance_pct: float
    first_pass_groundedness_pct: float
    final_groundedness_pct: float
    abstention_accuracy_pct: float
    trap_abstention_accuracy_pct: float
    root_cause_match_pct: float
    tool_citation_compliance_pct: float
    impact_f1: float
    p50_latency_ms: float
    p95_latency_ms: float
    avg_tool_calls: float
    avg_retries: float
    total_input_tokens: int
    total_output_tokens: int
    est_cost_per_100_incidents_usd: float
    prompt_version: str = PROMPT_VERSION
    dataset_path: str = "data/eval_dataset.jsonl"
    notes: str | None = None
    per_case_results: list[CaseEvalResult] = Field(default_factory=list)


def infer_deployment_tier(provider: str, model_name: str) -> DeploymentTier:
    """Classify a model run as `local` (on-prem) or `enterprise` (cloud API)."""
    provider_l = provider.strip().lower()
    model_l = model_name.strip().lower()
    if (
        "openai_compatible" in provider_l
        or "local" in provider_l
        or "ollama" in provider_l
        or any(hint in model_l for hint in _LOCAL_MODEL_HINTS)
    ):
        return "local"
    return "enterprise"


def load_eval_dataset(dataset_path: Path) -> list[EvalCase]:
    """Load and validate all golden evaluation cases from a JSONL file."""
    if not dataset_path.exists():
        raise FileNotFoundError(f"Evaluation dataset not found: {dataset_path}")

    cases: list[EvalCase] = []
    seen_ids: set[str] = set()
    for line_no, raw_line in enumerate(
        dataset_path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            payload = json.loads(stripped)
            case = EvalCase.model_validate(payload)
        except Exception as exc:
            raise ValueError(
                f"Invalid eval case at {dataset_path}:{line_no}: {exc}"
            ) from exc

        norm_id = case.incident_id.strip().upper()
        if norm_id in seen_ids:
            raise ValueError(f"Duplicate incident_id '{case.incident_id}' in {dataset_path}")
        seen_ids.add(norm_id)
        cases.append(case)

    if not cases:
        raise ValueError(f"Evaluation dataset is empty: {dataset_path}")
    return cases


def _normalize_text(text: str) -> tuple[str, str, str]:
    """Return raw-lower, punctuation-spaced, and compact forms for resilient keyword matching."""
    raw = text.lower()
    spaced = _MULTI_SPACE_RE.sub(" ", _PUNCT_SPACE_RE.sub(" ", raw)).strip()
    compact = re.sub(r"[^a-z0-9]+", "", raw)
    return raw, spaced, compact


def match_root_cause_keywords(
    report: InvestigationReport,
    expected_keywords: Sequence[str],
) -> tuple[bool, list[str]]:
    """Check whether the report's diagnosis covers the expected root-cause concepts."""
    if not expected_keywords:
        return True, []

    diagnostic_parts = [
        report.summary,
        *(cause.hypothesis for cause in report.probable_causes),
    ]
    raw_text, spaced_text, compact_text = _normalize_text("\n".join(diagnostic_parts))

    matched: list[str] = []
    for kw in expected_keywords:
        kw_raw, kw_spaced, kw_compact = _normalize_text(kw)
        if not kw_raw:
            continue
        if (
            kw_raw in raw_text
            or (kw_spaced and kw_spaced in spaced_text)
            or (len(kw_compact) >= 4 and kw_compact in compact_text)
        ):
            matched.append(kw)

    required_hits = min(2, len(expected_keywords))
    return len(matched) >= required_hits, matched


def compute_asset_f1(
    predicted: Sequence[str],
    expected: Sequence[str],
) -> tuple[float, float, float]:
    """Compute case-insensitive (precision, recall, f1) for `impacted_assets`."""
    pred_set = {item.strip().upper() for item in predicted if item.strip()}
    exp_set = {item.strip().upper() for item in expected if item.strip()}

    if not exp_set and not pred_set:
        return 1.0, 1.0, 1.0
    if not exp_set or not pred_set:
        return 0.0, 0.0, 0.0

    tp = len(pred_set & exp_set)
    precision = tp / len(pred_set)
    recall = tp / len(exp_set)
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return round(precision, 4), round(recall, 4), round(f1, 4)


def check_must_cite_tools(
    result: InvestigationRunResult,
    must_cite_tools: Sequence[str],
) -> tuple[bool, list[str]]:
    """Verify every required tool has at least one cited `EV-*` ID in the verified report."""
    if not must_cite_tools:
        return True, []

    cited_tools: set[str] = set()
    for ev_id in result.verification.cited_ids:
        entry = result.evidence_map.get(ev_id)
        if isinstance(entry, dict):
            tool_name = entry.get("tool_name")
            if isinstance(tool_name, str) and tool_name.strip():
                cited_tools.add(tool_name.strip())

    missing = [tool for tool in must_cite_tools if tool not in cited_tools]
    return len(missing) == 0, missing


def compute_percentile(values: Sequence[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0-100) over numeric values."""
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return round(ordered[0], 1)

    clamped = max(0.0, min(100.0, pct))
    rank = (clamped / 100.0) * (len(ordered) - 1)
    lower_idx = math.floor(rank)
    upper_idx = math.ceil(rank)
    if lower_idx == upper_idx:
        return round(ordered[lower_idx], 1)
    weight = rank - lower_idx
    interpolated = ordered[lower_idx] + weight * (ordered[upper_idx] - ordered[lower_idx])
    return round(interpolated, 1)


def grade_case(
    case: EvalCase,
    result: InvestigationRunResult | None,
    *,
    fallback_latency_ms: float = 0.0,
    error_message: str | None = None,
) -> CaseEvalResult:
    """Grade a single `InvestigationRunResult` (or runtime failure) against a golden `EvalCase`."""
    if result is None:
        return CaseEvalResult(
            incident_id=case.incident_id,
            category=case.category,
            expected_status=case.expected_status,
            schema_compliant=False,
            first_pass_valid=False,
            final_valid=False,
            abstention_correct=False,
            root_cause_matched=False if case.expected_status == "resolved_hypothesis" else None,
            impact_f1=0.0,
            impact_precision=0.0,
            impact_recall=0.0,
            tool_citation_compliant=False,
            missing_required_tools=list(case.must_cite_tools),
            latency_ms=round(fallback_latency_ms, 2),
            error_message=error_message or "Investigation failed before producing a report.",
        )

    is_verified = result.verification_status == "verified" and result.verification.is_valid
    status_matches = result.report.status == case.expected_status
    # Quarantined fallbacks emit insufficient_evidence deterministically; do NOT count them
    # as genuine model abstention compliance.
    abstention_correct = is_verified and status_matches

    if case.expected_status == "resolved_hypothesis":
        if is_verified and result.report.status == "resolved_hypothesis":
            rc_matched, matched_kw = match_root_cause_keywords(
                result.report,
                case.expected_root_cause_keywords,
            )
        else:
            rc_matched, matched_kw = False, []
    else:
        rc_matched, matched_kw = None, []

    if is_verified:
        precision, recall, f1 = compute_asset_f1(
            result.report.impacted_assets,
            case.expected_impacted_assets,
        )
        cite_ok, missing_tools = check_must_cite_tools(result, case.must_cite_tools)
    else:
        precision, recall, f1 = 0.0, 0.0, 0.0
        cite_ok, missing_tools = False, list(case.must_cite_tools)

    return CaseEvalResult(
        incident_id=case.incident_id,
        category=case.category,
        expected_status=case.expected_status,
        actual_status=result.report.status,
        verification_status=result.verification_status,
        schema_compliant=True,
        first_pass_valid=result.first_pass_valid,
        final_valid=is_verified,
        abstention_correct=abstention_correct,
        root_cause_matched=rc_matched,
        matched_keywords=matched_kw,
        impact_f1=f1,
        impact_precision=precision,
        impact_recall=recall,
        tool_citation_compliant=cite_ok,
        missing_required_tools=missing_tools,
        cited_evidence_count=len(result.verification.cited_ids),
        tool_calls_count=result.tool_calls_count,
        retry_count=result.retry_count,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        estimated_cost_usd=result.estimated_cost_usd,
        latency_ms=result.latency_ms,
        error_message=result.quarantine_reason,
    )


def aggregate_benchmark(
    case_results: Sequence[CaseEvalResult],
    *,
    model_name: str,
    provider: str,
    prompt_version: str = PROMPT_VERSION,
    dataset_path: str = "data/eval_dataset.jsonl",
    evaluated_at: str | None = None,
    notes: str | None = None,
) -> BenchmarkSummary:
    """Aggregate per-case grading results into a complete `BenchmarkSummary` scorecard."""
    total = len(case_results)
    if total == 0:
        raise ValueError("Cannot aggregate benchmark metrics over zero cases.")

    def _pct(count: int, denom: int) -> float:
        return round((count / denom) * 100.0, 2) if denom > 0 else 0.0

    schema_ok = sum(1 for c in case_results if c.schema_compliant)
    first_pass_ok = sum(1 for c in case_results if c.first_pass_valid)
    final_ok = sum(1 for c in case_results if c.final_valid)
    abstention_ok = sum(1 for c in case_results if c.abstention_correct)
    cite_ok = sum(1 for c in case_results if c.tool_citation_compliant)

    resolved_cases = [c for c in case_results if c.expected_status == "resolved_hypothesis"]
    trap_cases = [c for c in case_results if c.expected_status == "insufficient_evidence"]

    rc_matched_count = sum(1 for c in resolved_cases if c.root_cause_matched is True)
    trap_abstained_count = sum(1 for c in trap_cases if c.abstention_correct)

    latencies = [c.latency_ms for c in case_results]
    mean_impact_f1 = round(sum(c.impact_f1 for c in case_results) / total, 4)
    avg_tools = round(sum(c.tool_calls_count for c in case_results) / total, 2)
    avg_retries = round(sum(c.retry_count for c in case_results) / total, 2)
    total_in_tokens = sum(c.input_tokens for c in case_results)
    total_out_tokens = sum(c.output_tokens for c in case_results)
    total_cost = sum(c.estimated_cost_usd for c in case_results)
    cost_per_100 = round((total_cost / total) * 100.0, 4)

    return BenchmarkSummary(
        model_name=model_name,
        provider=provider,
        deployment_tier=infer_deployment_tier(provider, model_name),
        evaluated_at=evaluated_at or datetime.now(UTC).isoformat(),
        cases_count=total,
        resolved_cases_count=len(resolved_cases),
        trap_cases_count=len(trap_cases),
        schema_compliance_pct=_pct(schema_ok, total),
        first_pass_groundedness_pct=_pct(first_pass_ok, total),
        final_groundedness_pct=_pct(final_ok, total),
        abstention_accuracy_pct=_pct(abstention_ok, total),
        trap_abstention_accuracy_pct=(
            _pct(trap_abstained_count, len(trap_cases)) if trap_cases else 100.0
        ),
        root_cause_match_pct=(
            _pct(rc_matched_count, len(resolved_cases)) if resolved_cases else 100.0
        ),
        tool_citation_compliance_pct=_pct(cite_ok, total),
        impact_f1=mean_impact_f1,
        p50_latency_ms=compute_percentile(latencies, 50.0),
        p95_latency_ms=compute_percentile(latencies, 95.0),
        avg_tool_calls=avg_tools,
        avg_retries=avg_retries,
        total_input_tokens=total_in_tokens,
        total_output_tokens=total_out_tokens,
        est_cost_per_100_incidents_usd=cost_per_100,
        prompt_version=prompt_version,
        dataset_path=dataset_path,
        notes=notes,
        per_case_results=list(case_results),
    )


def load_existing_case_results(
    output_path: Path,
    *,
    provider: str,
    model_name: str,
) -> dict[str, CaseEvalResult]:
    """Load prior per-case results for `(provider, model_name)` to support `--resume-errors`."""
    if not output_path.exists():
        return {}
    raw_text = output_path.read_text(encoding="utf-8").strip()
    if not raw_text:
        return {}
    parsed = json.loads(raw_text)
    rows: list[dict[str, Any]] = []
    if isinstance(parsed, list):
        rows = [row for row in parsed if isinstance(row, dict)]
    elif isinstance(parsed, dict) and isinstance(parsed.get("results"), list):
        rows = [row for row in parsed["results"] if isinstance(row, dict)]

    target_key = (provider.strip().lower(), model_name.strip().lower())
    for row in rows:
        row_key = (
            str(row.get("provider", "")).strip().lower(),
            str(row.get("model_name") or row.get("model") or "").strip().lower(),
        )
        if row_key == target_key:
            prior: dict[str, CaseEvalResult] = {}
            for item in row.get("per_case_results") or []:
                if isinstance(item, dict):
                    validated = CaseEvalResult.model_validate(item)
                    prior[validated.incident_id.upper()] = validated
            return prior
    return {}


def upsert_benchmark_results(
    output_path: Path,
    summary: BenchmarkSummary,
) -> list[dict[str, Any]]:
    """Append or update a model's benchmark row inside `data/benchmark_results.json`."""
    existing: list[dict[str, Any]] = []
    if output_path.exists():
        raw_text = output_path.read_text(encoding="utf-8").strip()
        if raw_text:
            parsed = json.loads(raw_text)
            if isinstance(parsed, list):
                existing = [row for row in parsed if isinstance(row, dict)]
            elif isinstance(parsed, dict) and isinstance(parsed.get("results"), list):
                existing = [row for row in parsed["results"] if isinstance(row, dict)]

    new_row = summary.model_dump(mode="json")
    target_key = (summary.provider.strip().lower(), summary.model_name.strip().lower())

    replaced = False
    updated_rows: list[dict[str, Any]] = []
    for row in existing:
        row_key = (
            str(row.get("provider", "")).strip().lower(),
            str(row.get("model_name") or row.get("model") or "").strip().lower(),
        )
        if row_key == target_key:
            updated_rows.append(new_row)
            replaced = True
        else:
            updated_rows.append(row)

    if not replaced:
        updated_rows.append(new_row)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(updated_rows, indent=2) + "\n", encoding="utf-8")
    return updated_rows


def render_markdown_scorecard(
    summary: BenchmarkSummary,
    all_rows: Sequence[dict[str, Any]] | None = None,
) -> str:
    """Format a clean Markdown executive scorecard and per-case evaluation breakdown."""
    lines: list[str] = [
        f"# DQ Investigator Model Benchmark Scorecard — `{summary.model_name}`",
        "",
        (
            f"- **Provider:** `{summary.provider}` (`{summary.deployment_tier.upper()}`)"
            f" | **Prompt:** `{summary.prompt_version}`"
            f" | **Cases:** `{summary.cases_count}` "
            f"({summary.resolved_cases_count} resolved, "
            f"{summary.trap_cases_count} abstention traps)"
        ),
        f"- **Evaluated At:** `{summary.evaluated_at}` | **Dataset:** `{summary.dataset_path}`",
        "",
        "## Aggregate Scorecard",
        "",
        "| Metric | Score |",
        "| --- | ---: |",
        f"| Schema Compliance | {summary.schema_compliance_pct:.1f}% |",
        f"| First-Pass Groundedness | {summary.first_pass_groundedness_pct:.1f}% |",
        f"| Final Groundedness (Post-Retry) | {summary.final_groundedness_pct:.1f}% |",
        f"| Abstention Accuracy (All Cases) | {summary.abstention_accuracy_pct:.1f}% |",
        f"| Trap Abstention Accuracy (Traps Only) | {summary.trap_abstention_accuracy_pct:.1f}% |",
        f"| Root-Cause Match (Resolved Cases) | {summary.root_cause_match_pct:.1f}% |",
        f"| Required Tool Citation Compliance | {summary.tool_citation_compliance_pct:.1f}% |",
        f"| Impacted Asset F1 | {summary.impact_f1:.4f} |",
        (
            f"| P50 Latency | {summary.p50_latency_ms / 1000.0:.2f}s "
            f"({summary.p50_latency_ms:.0f} ms) |"
        ),
        (
            f"| P95 Latency | {summary.p95_latency_ms / 1000.0:.2f}s "
            f"({summary.p95_latency_ms:.0f} ms) |"
        ),
        f"| Avg Tool Calls / Retries | {summary.avg_tool_calls:.2f} / {summary.avg_retries:.2f} |",
        (
            f"| Total Tokens (In / Out) | "
            f"{summary.total_input_tokens:,} / {summary.total_output_tokens:,} |"
        ),
        f"| Est. Cost / 100 Incidents | ${summary.est_cost_per_100_incidents_usd:.4f} |",
        "",
        "## Per-Case Breakdown",
        "",
        (
            "| Incident | Expected | Actual | Gate | 1st-Pass | Retries | "
            "RC Match | Impact F1 | Tool Cite | Latency |"
        ),
        "| --- | --- | --- | --- | :---: | ---: | :---: | ---: | :---: | ---: |",
    ]

    for c in summary.per_case_results:
        expected_short = "resolved" if c.expected_status == "resolved_hypothesis" else "abstain"
        if c.actual_status is None:
            actual_short = "ERROR"
        elif c.actual_status == "resolved_hypothesis":
            actual_short = "resolved"
        else:
            actual_short = "abstain"

        gate_label = (c.verification_status or "error").upper()
        first_pass_label = "PASS" if c.first_pass_valid else "FAIL"
        rc_label = (
            "N/A"
            if c.root_cause_matched is None
            else ("PASS" if c.root_cause_matched else "FAIL")
        )
        cite_label = "PASS" if c.tool_citation_compliant else "FAIL"
        lines.append(
            f"| {c.incident_id} | {expected_short} | {actual_short} | {gate_label} | "
            f"{first_pass_label} | {c.retry_count} | {rc_label} | {c.impact_f1:.3f} | "
            f"{cite_label} | {c.latency_ms / 1000.0:.2f}s |"
        )

    if all_rows and len(all_rows) > 1:
        lines.extend(
            [
                "",
                "## Model Comparison Matrix (`benchmark_results.json`)",
                "",
                (
                    "| Model | Provider | 1st-Pass Grounded | Final Grounded | "
                    "Abstention | Root-Cause | Impact F1 | P50 Latency | Cost / 100 |"
                ),
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in all_rows:
            m_name = str(row.get("model_name") or row.get("model") or "unknown")
            prov = str(row.get("provider", "unknown"))
            fp = float(row.get("first_pass_groundedness_pct", 0.0))
            fg = float(row.get("final_groundedness_pct", 0.0))
            ab = float(row.get("abstention_accuracy_pct", 0.0))
            rc = float(row.get("root_cause_match_pct", 0.0))
            f1 = float(row.get("impact_f1", 0.0))
            p50_s = float(row.get("p50_latency_ms", 0.0)) / 1000.0
            cost = float(row.get("est_cost_per_100_incidents_usd", 0.0))
            lines.append(
                f"| `{m_name}` | `{prov}` | {fp:.1f}% | {fg:.1f}% | "
                f"{ab:.1f}% | {rc:.1f}% | {f1:.4f} | {p50_s:.2f}s | ${cost:.4f} |"
            )

    return "\n".join(lines) + "\n"


async def run_benchmark(
    cases: Sequence[EvalCase],
    *,
    repo: DataReliabilityRepository,
    model: Model,
    settings: Settings,
    provider_name: str,
    dataset_path: str = "data/eval_dataset.jsonl",
    concurrency: int = 1,
    case_delay_sec: float = 0.0,
    transient_retries: int = 3,
    notes: str | None = None,
    on_case_complete: Callable[[int, int, CaseEvalResult], None] | None = None,
) -> BenchmarkSummary:
    """Execute all golden eval cases through the real verifier-gated `InvestigationRunner`."""
    if not cases:
        raise ValueError("No evaluation cases to run.")

    runner = InvestigationRunner(
        repo=repo,
        model=model,
        settings=settings,
        provider_name=provider_name,
    )
    resolved_model_name = resolve_model_name(model, fallback=settings.llm_model)
    sem = asyncio.Semaphore(max(1, concurrency))
    ordered_results: list[CaseEvalResult | None] = [None] * len(cases)
    completed_counter = 0

    async def _eval_one(index: int, case: EvalCase) -> None:
        nonlocal completed_counter
        async with sem:
            if case_delay_sec > 0 and index > 0:
                await asyncio.sleep(case_delay_sec)

            started = time.perf_counter()
            run_result: InvestigationRunResult | None = None
            err_msg: str | None = None

            max_attempts = max(0, transient_retries) + 1
            for attempt in range(max_attempts):
                try:
                    run_result = await runner.run(case.incident_id)
                    err_msg = None
                    break
                except Exception as exc:
                    err_msg = f"{type(exc).__name__}: {exc}"
                    delay_sec = parse_transient_retry_delay_sec(exc, attempt)
                    if delay_sec is not None and attempt + 1 < max_attempts:
                        await asyncio.sleep(delay_sec)
                        started = time.perf_counter()
                        continue
                    break

            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

            graded = grade_case(
                case,
                run_result,
                fallback_latency_ms=elapsed_ms,
                error_message=err_msg,
            )
            ordered_results[index] = graded
            completed_counter += 1
            if on_case_complete is not None:
                on_case_complete(completed_counter, len(cases), graded)

    await asyncio.gather(*(_eval_one(idx, case) for idx, case in enumerate(cases)))
    final_results = [item for item in ordered_results if item is not None]

    return aggregate_benchmark(
        final_results,
        model_name=resolved_model_name,
        provider=provider_name,
        prompt_version=PROMPT_VERSION,
        dataset_path=dataset_path,
        notes=notes,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for `evals/benchmark.py`."""
    parser = argparse.ArgumentParser(
        description=(
            "Run the automated 20-case golden evaluation suite against Gemini or "
            "local OpenAI-compatible models and update data/benchmark_results.json."
        )
    )
    parser.add_argument(
        "--provider",
        choices=list(_VALID_PROVIDERS),
        default=None,
        help="LLM provider override (gemini_api, vertex_enterprise, openai_compatible).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model identifier (e.g., gemini-4-hydrogen, gemini-4-argon, gemma4-e2b-ft).",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="OpenAI-compatible base URL (e.g., http://localhost:11434/v1).",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="Optional API key override for the selected provider.",
    )
    parser.add_argument(
        "--vertex-project",
        default=None,
        help="GCP project ID when using --provider vertex_enterprise.",
    )
    parser.add_argument(
        "--vertex-location",
        default=None,
        help="GCP region when using --provider vertex_enterprise.",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=None,
        help="Path to golden JSONL eval dataset (default: data/eval_dataset.jsonl).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Path to benchmark results JSON file (default: data/benchmark_results.json).",
    )
    parser.add_argument(
        "--markdown-out",
        type=Path,
        default=None,
        help="Optional path to also write the rendered Markdown scorecard.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="Max concurrent incident evaluations (default: 1 for rate-limit safety).",
    )
    parser.add_argument(
        "--case-delay-sec",
        type=float,
        default=0.0,
        help="Optional pause in seconds between cases to stay within RPM quotas.",
    )
    parser.add_argument(
        "--transient-retries",
        type=int,
        default=3,
        help="Max backoff retries on transient HTTP 503 or per-minute 429 errors (default: 3).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional cap on number of cases to run (useful for quick smoke tests).",
    )
    parser.add_argument(
        "--incident-ids",
        default=None,
        help="Optional comma-separated subset of incident IDs to evaluate.",
    )
    parser.add_argument(
        "--max-tool-calls",
        type=int,
        default=None,
        help="Override per-incident tool call budget.",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=None,
        help="Override deterministic verifier self-correction retry limit.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Override per-incident agent timeout in seconds.",
    )
    parser.add_argument(
        "--notes",
        default=None,
        help="Optional annotation string stored with the benchmark entry.",
    )
    parser.add_argument(
        "--resume-errors",
        action="store_true",
        help=(
            "Reuse previously completed cases from --output for the same (provider, model) "
            "and re-run only cases that errored or were missing."
        ),
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Print the Markdown scorecard without modifying data/benchmark_results.json.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for executing the automated model evaluation suite."""
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    base_settings = Settings()
    selected_provider: LLMProvider = cast(
        LLMProvider, args.provider if args.provider is not None else base_settings.llm_provider
    )
    selected_model = (args.model if args.model is not None else base_settings.llm_model).strip()

    updates: dict[str, Any] = {
        "llm_provider": selected_provider,
        "llm_model": selected_model,
    }
    if args.base_url is not None:
        updates["openai_base_url"] = args.base_url
    if args.api_key is not None:
        if selected_provider == "openai_compatible":
            updates["openai_api_key"] = args.api_key
        elif selected_provider == "gemini_api":
            updates["gemini_api_key"] = args.api_key
    if args.vertex_project is not None:
        updates["vertex_project"] = args.vertex_project
    if args.vertex_location is not None:
        updates["vertex_location"] = args.vertex_location
    if args.max_tool_calls is not None:
        updates["max_tool_calls"] = args.max_tool_calls
    if args.max_retries is not None:
        updates["max_verification_retries"] = args.max_retries
    if args.timeout is not None:
        updates["agent_timeout_sec"] = args.timeout

    settings = base_settings.model_copy(update=updates)
    dataset_path = args.dataset if args.dataset is not None else settings.resolved_eval_dataset_path
    output_path = (
        args.output if args.output is not None else settings.resolved_benchmark_results_path
    )

    cases = load_eval_dataset(dataset_path)
    if args.incident_ids:
        wanted = {
            part.strip().upper()
            for part in args.incident_ids.split(",")
            if part.strip()
        }
        cases = [c for c in cases if c.incident_id.upper() in wanted]
    if args.limit is not None:
        cases = cases[: max(1, args.limit)]

    if not cases:
        print("No matching evaluation cases found.", file=sys.stderr)
        return 1

    repo = build_eval_repository(settings)
    llm_model = build_model(settings, model_name=selected_model, provider=selected_provider)

    concurrency = max(1, args.concurrency)
    case_delay_sec = max(0.0, args.case_delay_sec)
    transient_retries = max(0, args.transient_retries)

    def _on_progress(done: int, total: int, graded: CaseEvalResult) -> None:
        gate = (graded.verification_status or "error").upper()
        rc_tag = (
            "N/A"
            if graded.root_cause_matched is None
            else ("RC:OK" if graded.root_cause_matched else "RC:MISS")
        )
        abs_tag = "ABS:OK" if graded.abstention_correct else "ABS:MISS"
        err_suffix = ""
        if graded.verification_status is None and graded.error_message:
            short_err = graded.error_message.replace("\n", " ")[:120]
            err_suffix = f" | err={short_err}"
        print(
            f"  [{done:02d}/{total:02d}] {graded.incident_id} | {gate:11s} | "
            f"1st={str(graded.first_pass_valid):5s} | {abs_tag:8s} | {rc_tag:7s} | "
            f"F1={graded.impact_f1:.2f} | retries={graded.retry_count} | "
            f"{graded.latency_ms / 1000.0:.2f}s{err_suffix}",
            file=sys.stderr,
            flush=True,
        )

    try:
        rel_dataset = str(dataset_path.relative_to(Path.cwd())).replace("\\", "/")
    except ValueError:
        rel_dataset = str(dataset_path).replace("\\", "/")

    prior_ok_by_id: dict[str, CaseEvalResult] = {}
    cases_to_run = cases
    if args.resume_errors:
        existing_cases = load_existing_case_results(
            output_path,
            provider=selected_provider,
            model_name=selected_model,
        )
        prior_ok_by_id = {
            cid: res for cid, res in existing_cases.items() if res.schema_compliant
        }
        cases_to_run = [c for c in cases if c.incident_id.upper() not in prior_ok_by_id]

    if cases_to_run:
        print(
            f"Running DQ Investigator benchmark: model={selected_model} "
            f"provider={selected_provider} cases={len(cases_to_run)}/{len(cases)} "
            f"concurrency={concurrency}",
            file=sys.stderr,
            flush=True,
        )
        partial_summary = asyncio.run(
            run_benchmark(
                cases_to_run,
                repo=repo,
                model=llm_model,
                settings=settings,
                provider_name=selected_provider,
                dataset_path=rel_dataset,
                concurrency=concurrency,
                case_delay_sec=case_delay_sec,
                transient_retries=transient_retries,
                notes=args.notes,
                on_case_complete=_on_progress,
            )
        )
        fresh_by_id = {r.incident_id.upper(): r for r in partial_summary.per_case_results}
        merged_results = [
            fresh_by_id[c.incident_id.upper()]
            if c.incident_id.upper() in fresh_by_id
            else prior_ok_by_id[c.incident_id.upper()]
            for c in cases
        ]
        summary = aggregate_benchmark(
            merged_results,
            model_name=partial_summary.model_name,
            provider=selected_provider,
            prompt_version=PROMPT_VERSION,
            dataset_path=rel_dataset,
            notes=args.notes,
        )
    else:
        print(
            f"All {len(cases)} cases already completed cleanly for {selected_model}.",
            file=sys.stderr,
            flush=True,
        )
        merged_results = [prior_ok_by_id[c.incident_id.upper()] for c in cases]
        summary = aggregate_benchmark(
            merged_results,
            model_name=selected_model,
            provider=selected_provider,
            prompt_version=PROMPT_VERSION,
            dataset_path=rel_dataset,
            notes=args.notes,
        )

    all_rows: list[dict[str, Any]] | None = None
    if not args.no_save:
        all_rows = upsert_benchmark_results(output_path, summary)
        print(f"Updated benchmark results: {output_path}", file=sys.stderr, flush=True)

    markdown = render_markdown_scorecard(summary, all_rows=all_rows)
    if args.markdown_out is not None:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(markdown, encoding="utf-8")

    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
