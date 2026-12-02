"""Fixture-backed read-only repository implementation for local dev and testing."""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from dq_investigator.config import Settings
from dq_investigator.repositories.base import (
    AirflowLogExcerpt,
    BusinessRule,
    DataReliabilityRepository,
    FailedCheckRecord,
    HistoricalIncident,
    IncidentDetail,
    IncidentSummary,
    LineageEdge,
    LineageGraph,
    LineageNode,
    MetricPoint,
    PipelineLayer,
)

_LAYER_ORDER: dict[PipelineLayer, int] = {
    "SOURCE": 0,
    "STAGING": 1,
    "ODS": 2,
    "DDS": 3,
    "REPORT": 4,
}

_CHECK_STATUS_PRIORITY: dict[str, int] = {
    "failed": 0,
    "warning": 1,
    "passed": 2,
}

_SIMILARITY_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "that",
        "this",
        "error",
        "failed",
        "failure",
        "warning",
        "check",
        "table",
        "data",
        "row",
        "rows",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_EVIDENCE_ID_CLEAN_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def tokenize_signature(text: str) -> set[str]:
    """Tokenize an error signature into normalized meaningful keywords."""
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall(text.lower()):
        parts = [raw, *raw.split("_")] if "_" in raw else [raw]
        for token in parts:
            if len(token) >= 3 and token not in _SIMILARITY_STOPWORDS:
                tokens.add(token)
    return tokens


def score_historical_incident(
    record: HistoricalIncident,
    error_signature: str,
    table_name: str,
) -> float:
    """Compute a deterministic similarity score in [0.0, 1.0] for a past incident."""
    table_norm = table_name.strip().lower()
    related_lower = {record.table_name.lower(), *(t.lower() for t in record.related_tables)}
    table_match = bool(table_norm) and table_norm in related_lower

    query_tokens = tokenize_signature(error_signature)
    record_tokens = tokenize_signature(record.error_signature)
    overlap = query_tokens & record_tokens
    overlap_count = len(overlap)

    if overlap_count > 0:
        denom = max(min(len(query_tokens), len(record_tokens)), 1)
        token_score = overlap_count / denom
    else:
        token_score = 0.0

    if table_match:
        return round(min(1.0, 0.5 + 0.5 * token_score), 3)

    # Without a table match, require at least 2 overlapping tokens (or 1 long specific token).
    single_specific_match = (
        overlap_count == 1
        and len(query_tokens) == 1
        and len(next(iter(overlap))) >= 5
    )
    if overlap_count >= 2 or single_specific_match:
        return round(min(1.0, 0.5 * token_score), 3)

    return 0.0


def build_lineage_evidence_id(prefix: str, table_name: str) -> str:
    """Build a stable EV-LIN-* identifier for a lineage lookup."""
    cleaned = _EVIDENCE_ID_CLEAN_RE.sub("_", table_name.strip().upper()).strip("_")
    suffix = cleaned or "UNKNOWN"
    return f"{prefix}-{suffix}"


class MockRepository:
    """Read-only repository backed by JSON fixtures in `data/fixtures/` (plus optional overlays)."""

    def __init__(
        self,
        fixtures_dir: Path | None = None,
        *,
        extra_fixtures_dirs: Sequence[Path] | None = None,
    ) -> None:
        self._fixtures_dir = (
            fixtures_dir if fixtures_dir is not None else Settings().resolved_fixtures_dir
        )
        self._extra_fixtures_dirs: tuple[Path, ...] = tuple(extra_fixtures_dirs or ())
        self._incidents: list[IncidentDetail] = []
        self._incidents_by_id: dict[str, IncidentDetail] = {}
        self._checks: list[FailedCheckRecord] = []
        self._metrics: dict[tuple[str, str], list[MetricPoint]] = {}
        self._logs: list[AirflowLogExcerpt] = []
        self._lineage_prefix: str = "EV-LIN"
        self._lineage_nodes: dict[str, LineageNode] = {}
        self._lineage_nodes_lower: dict[str, str] = {}
        self._lineage_edges: list[LineageEdge] = []
        self._rules: list[BusinessRule] = []
        self._past_incidents: list[HistoricalIncident] = []
        self._load_fixtures()

    def _read_json(self, directory: Path, filename: str) -> Any:
        path = directory / filename
        if not path.exists():
            raise FileNotFoundError(f"Fixture file not found: {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _load_fixtures_from_dir(self, directory: Path, *, is_primary: bool) -> None:
        raw_incidents: list[dict[str, Any]] = self._read_json(directory, "incidents.json")
        for item in raw_incidents:
            inc = IncidentDetail.model_validate(item)
            key = inc.incident_id.lower()
            if key in self._incidents_by_id:
                raise ValueError(f"Duplicate incident_id '{inc.incident_id}' in {directory}")
            self._incidents.append(inc)
            self._incidents_by_id[key] = inc

        raw_checks: list[dict[str, Any]] = self._read_json(directory, "checks.json")
        self._checks.extend(FailedCheckRecord.model_validate(item) for item in raw_checks)

        raw_metrics: list[dict[str, Any]] = self._read_json(directory, "metrics.json")
        for series in raw_metrics:
            evidence_id = str(series["evidence_id"])
            table_name = str(series["table_name"])
            metric_name = str(series["metric_name"])
            unit = str(series.get("unit", ""))
            points = [
                MetricPoint.model_validate(
                    {
                        **pt,
                        "evidence_id": evidence_id,
                        "table_name": table_name,
                        "metric_name": metric_name,
                        "unit": unit,
                    }
                )
                for pt in series.get("points", [])
            ]
            points.sort(key=lambda p: p.metric_date)
            self._metrics[(table_name.lower(), metric_name.lower())] = points

        raw_logs: list[dict[str, Any]] = self._read_json(directory, "airflow_logs.json")
        self._logs.extend(AirflowLogExcerpt.model_validate(item) for item in raw_logs)

        raw_lineage: dict[str, Any] = self._read_json(directory, "lineage.json")
        if is_primary:
            self._lineage_prefix = str(raw_lineage.get("evidence_id_prefix", "EV-LIN"))
        for raw_node in raw_lineage.get("nodes", []):
            node = LineageNode.model_validate(raw_node)
            self._lineage_nodes[node.id] = node
            self._lineage_nodes_lower[node.id.lower()] = node.id
            self._lineage_nodes_lower[node.name.lower()] = node.id
        self._lineage_edges.extend(
            LineageEdge.model_validate(raw_edge) for raw_edge in raw_lineage.get("edges", [])
        )

        raw_rules: list[dict[str, Any]] = self._read_json(directory, "business_rules.json")
        self._rules.extend(BusinessRule.model_validate(item) for item in raw_rules)

        raw_past: list[dict[str, Any]] = self._read_json(directory, "past_incidents.json")
        self._past_incidents.extend(HistoricalIncident.model_validate(item) for item in raw_past)

    def _load_fixtures(self) -> None:
        self._load_fixtures_from_dir(self._fixtures_dir, is_primary=True)
        for extra_dir in self._extra_fixtures_dirs:
            self._load_fixtures_from_dir(extra_dir, is_primary=False)

    def list_incidents(self, status: str | None = None) -> list[IncidentSummary]:
        status_filter = status.strip().lower() if status is not None and status.strip() else None
        results: list[IncidentSummary] = []
        for inc in self._incidents:
            if status_filter is not None and inc.status.lower() != status_filter:
                continue
            results.append(IncidentSummary.model_validate(inc.model_dump()))
        return results

    def get_incident_details(self, incident_id: str) -> IncidentDetail | None:
        match = self._incidents_by_id.get(incident_id.strip().lower())
        return match.model_copy(deep=True) if match is not None else None

    def get_failed_checks(self, incident_id: str) -> list[FailedCheckRecord]:
        target = incident_id.strip().lower()
        matched = [
            chk.model_copy(deep=True)
            for chk in self._checks
            if chk.incident_id.lower() == target
        ]
        matched.sort(
            key=lambda c: (_CHECK_STATUS_PRIORITY.get(c.status.lower(), 99), c.executed_at)
        )
        return matched

    def get_metric_history(
        self,
        table_name: str,
        metric_name: str,
        days: int = 90,
    ) -> list[MetricPoint]:
        if days <= 0:
            return []
        key = (table_name.strip().lower(), metric_name.strip().lower())
        series = self._metrics.get(key, [])
        sliced = series[-days:] if len(series) > days else series
        return [pt.model_copy(deep=True) for pt in sliced]

    def get_airflow_logs(
        self,
        job_id: str,
        run_date: str,
    ) -> list[AirflowLogExcerpt]:
        job_norm = job_id.strip().lower()
        date_norm = run_date.strip()
        matched = [
            log.model_copy(deep=True)
            for log in self._logs
            if log.job_id.lower() == job_norm and log.run_date == date_norm
        ]
        matched.sort(key=lambda item: item.attempt_number)
        return matched

    def get_lineage(self, table_name: str) -> LineageGraph:
        canonical_id = self._lineage_nodes_lower.get(table_name.strip().lower())
        if canonical_id is None:
            cleaned_name = table_name.strip()
            return LineageGraph(
                evidence_id=build_lineage_evidence_id(self._lineage_prefix, cleaned_name),
                root_table=cleaned_name,
                lineage_complete=False,
            )

        upstream_adj: dict[str, list[str]] = {}
        downstream_adj: dict[str, list[str]] = {}
        undirected_adj: dict[str, list[str]] = {}
        for edge in self._lineage_edges:
            downstream_adj.setdefault(edge.source, []).append(edge.target)
            upstream_adj.setdefault(edge.target, []).append(edge.source)
            undirected_adj.setdefault(edge.source, []).append(edge.target)
            undirected_adj.setdefault(edge.target, []).append(edge.source)

        def _bfs(start: str, adj: dict[str, list[str]], include_start: bool) -> set[str]:
            visited: set[str] = {start}
            queue: deque[str] = deque([start])
            while queue:
                curr = queue.popleft()
                for nxt in adj.get(curr, []):
                    if nxt not in visited:
                        visited.add(nxt)
                        queue.append(nxt)
            if not include_start:
                visited.discard(start)
            return visited

        upstream_ids = _bfs(canonical_id, upstream_adj, include_start=False)
        downstream_ids = _bfs(canonical_id, downstream_adj, include_start=False)
        component_ids = _bfs(canonical_id, undirected_adj, include_start=True)

        nodes = [
            self._lineage_nodes[nid].model_copy(deep=True)
            for nid in component_ids
            if nid in self._lineage_nodes
        ]
        nodes.sort(key=lambda n: (_LAYER_ORDER[n.layer], n.id))

        edges = [
            edge.model_copy(deep=True)
            for edge in self._lineage_edges
            if edge.source in component_ids and edge.target in component_ids
        ]

        root_node = self._lineage_nodes[canonical_id]
        impacted_reports = sorted(
            nid
            for nid in downstream_ids
            if nid in self._lineage_nodes
            and self._lineage_nodes[nid].layer == "REPORT"
            and self._lineage_nodes[nid].status != "healthy"
        )

        return LineageGraph(
            evidence_id=build_lineage_evidence_id(self._lineage_prefix, canonical_id),
            root_table=canonical_id,
            lineage_complete=root_node.lineage_complete and len(edges) > 0,
            nodes=nodes,
            edges=edges,
            upstream_tables=sorted(upstream_ids),
            downstream_tables=sorted(downstream_ids),
            impacted_reports=impacted_reports,
        )

    def get_business_rules(self, table_name: str) -> list[BusinessRule]:
        target = table_name.strip().lower()
        return [
            rule.model_copy(deep=True)
            for rule in self._rules
            if rule.table_name.lower() == target
        ]

    def get_similar_past_incidents(
        self,
        error_signature: str,
        table_name: str,
    ) -> list[HistoricalIncident]:
        scored: list[tuple[float, HistoricalIncident]] = []
        for record in self._past_incidents:
            score = score_historical_incident(record, error_signature, table_name)
            if score >= 0.25:
                scored.append((score, record.model_copy(update={"similarity_score": score})))
        scored.sort(key=lambda pair: (-pair[0], pair[1].resolved_at), reverse=False)
        return [item for _, item in scored]


def build_eval_repository(settings: Settings | None = None) -> DataReliabilityRepository:
    """Build the read-only repository used by automated evaluation suites.

    When `data_backend == "mock"`, overlays `data/eval_fixtures/` onto the 8 base scenarios in
    `data/fixtures/` so all 20 golden evaluation cases are served through the standard
    `DataReliabilityRepository` interface without direct fixture reads in `evals/`.
    """
    resolved = settings if settings is not None else Settings()
    if resolved.data_backend == "doris":
        from dq_investigator.repositories.doris_repo import DorisRepository

        return DorisRepository(resolved)

    extra_dirs: list[Path] = []
    eval_dir = resolved.resolved_eval_fixtures_dir
    if eval_dir.exists():
        extra_dirs.append(eval_dir)
    return MockRepository(
        resolved.resolved_fixtures_dir,
        extra_fixtures_dirs=extra_dirs,
    )
