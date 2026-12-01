"""Strict read-only Apache Doris repository adapter (MySQL protocol / FE port 9030)."""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL

from dq_investigator.config import Settings
from dq_investigator.repositories.base import (
    AirflowLogExcerpt,
    AssetStatus,
    BusinessRule,
    FailedCheckRecord,
    HistoricalIncident,
    IncidentDetail,
    IncidentSeverity,
    IncidentSummary,
    LineageEdge,
    LineageGraph,
    LineageNode,
    MetricPoint,
    PipelineLayer,
)
from dq_investigator.repositories.mock_repo import (
    build_lineage_evidence_id,
    score_historical_incident,
)


class ReadOnlyViolationError(ValueError):
    """Raised when a query violates the strict read-only warehouse boundary."""


DEFAULT_DORIS_TABLES: dict[str, str] = {
    "incidents": "DQ_INCIDENTS",
    "check_results": "DQ_CHECK_RESULTS",
    "metric_values": "DQ_METRIC_VALUES",
    "metadata": "DQ_METADATA",
    "lineage_edges": "DQ_LINEAGE_EDGES",
    "airflow_logs": "DQ_AIRFLOW_LOG_EXCERPTS",
    "incident_feedback": "DQ_INCIDENT_FEEDBACK",
}

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_CONDITIONAL_COMMENT_RE = re.compile(r"/\*!")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"(?:--[^\r\n]*|#[^\r\n]*)")
_ALLOWED_START_RE = re.compile(r"^(?:SELECT|WITH)\b", re.IGNORECASE)

_FORBIDDEN_SQL_RE = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|ALTER|DROP|TRUNCATE|CREATE|GRANT|REVOKE|"
    r"REPLACE|MERGE|LOAD|CALL|EXEC|EXECUTE|SET|USE|LOCK|UNLOCK|"
    r"KILL|PREPARE|DEALLOCATE|RENAME|HANDLER|SHUTDOWN|FLUSH|RESET|PURGE|ADMIN"
    r")\b|\bINTO\s+(?:OUTFILE|DUMPFILE)\b|\bINTO\s+@|\bFOR\s+UPDATE\b",
    re.IGNORECASE,
)

_NEGATIVE_LIMIT_RE = re.compile(r"\bLIMIT\s+(?:-\d+|\d+\s*,\s*-\d+)\b", re.IGNORECASE)

# Trailing LIMIT patterns:
# 1) LIMIT <offset>, <count>  (literal int or :param)
_LIMIT_COMMA_RE = re.compile(
    r"\bLIMIT\s+(?P<offset>\d+|:[A-Za-z_][A-Za-z0-9_]*)\s*,\s*"
    r"(?P<count>\d+|:[A-Za-z_][A-Za-z0-9_]*)\s*$",
    re.IGNORECASE,
)
# 2) LIMIT <count> [OFFSET <offset>] (literal int or :param)
_LIMIT_OFFSET_RE = re.compile(
    r"\bLIMIT\s+(?P<count>\d+|:[A-Za-z_][A-Za-z0-9_]*)"
    r"(?:\s+OFFSET\s+(?P<offset>\d+|:[A-Za-z_][A-Za-z0-9_]*))?\s*$",
    re.IGNORECASE,
)

_VALID_LAYERS: frozenset[str] = frozenset({"SOURCE", "STAGING", "ODS", "DDS", "REPORT"})
_VALID_STATUSES: frozenset[str] = frozenset({"healthy", "degraded", "failed"})
_VALID_SEVERITIES: frozenset[str] = frozenset({"critical", "high", "medium", "low"})
_LAYER_ORDER: dict[PipelineLayer, int] = {
    "SOURCE": 0,
    "STAGING": 1,
    "ODS": 2,
    "DDS": 3,
    "REPORT": 4,
}


def _validate_identifier(identifier: str) -> str:
    cleaned = identifier.strip()
    if not cleaned or not _IDENTIFIER_RE.match(cleaned):
        raise ReadOnlyViolationError(f"Invalid SQL table identifier: {identifier!r}")
    if _FORBIDDEN_SQL_RE.search(cleaned):
        raise ReadOnlyViolationError(f"Forbidden SQL keyword in table identifier: {identifier!r}")
    return cleaned


def validate_and_prepare_read_only_sql(
    sql: str,
    max_rows: int,
    params: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Validate that SQL is a single read-only SELECT/WITH query with bounded LIMIT.

    Returns:
        A tuple of `(prepared_sql, safe_params)` guaranteed to:
        - contain no comments, stacked statements, or DDL/DML keywords,
        - start with SELECT or WITH, and
        - enforce `LIMIT <= max_rows`.
    """
    if max_rows < 1:
        raise ValueError("max_rows must be >= 1.")

    if not isinstance(sql, str) or not sql.strip():
        raise ReadOnlyViolationError("SQL query must not be empty.")

    if _CONDITIONAL_COMMENT_RE.search(sql):
        raise ReadOnlyViolationError(
            "MySQL/Doris conditional SQL comments (/*! ... */) are forbidden."
        )

    # Reject unclosed block comments before stripping balanced ones.
    without_blocks = _BLOCK_COMMENT_RE.sub(" ", sql)
    if "/*" in without_blocks or "*/" in without_blocks:
        raise ReadOnlyViolationError("Unbalanced SQL block comment detected.")

    cleaned = _LINE_COMMENT_RE.sub(" ", without_blocks).strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()

    if not cleaned:
        raise ReadOnlyViolationError("SQL query is empty after comment stripping.")

    if ";" in cleaned:
        raise ReadOnlyViolationError("Stacked or multi-statement SQL queries are forbidden.")

    if not _ALLOWED_START_RE.match(cleaned):
        raise ReadOnlyViolationError("Only SELECT or WITH read-only queries are permitted.")

    forbidden_match = _FORBIDDEN_SQL_RE.search(cleaned)
    if forbidden_match is not None:
        raise ReadOnlyViolationError(
            f"Forbidden SQL operation detected: '{forbidden_match.group(0).upper()}'."
        )

    if _NEGATIVE_LIMIT_RE.search(cleaned):
        raise ReadOnlyViolationError("Negative LIMIT clause is forbidden.")

    safe_params: dict[str, Any] = dict(params) if params is not None else {}

    def _clamp_limit_token(token: str) -> str:
        if token.startswith(":"):
            param_name = token[1:]
            if param_name not in safe_params:
                raise ReadOnlyViolationError(
                    f"Missing bind parameter '{param_name}' for LIMIT clause."
                )
            raw_val = safe_params[param_name]
            try:
                int_val = int(raw_val)
            except (TypeError, ValueError) as exc:
                raise ReadOnlyViolationError(
                    f"LIMIT parameter '{param_name}' must be an integer."
                ) from exc
            if int_val < 0:
                raise ReadOnlyViolationError(f"LIMIT parameter '{param_name}' cannot be negative.")
            safe_params[param_name] = min(int_val, max_rows)
            return token
        int_val = int(token)
        return str(min(int_val, max_rows))

    comma_match = _LIMIT_COMMA_RE.search(cleaned)
    if comma_match is not None:
        clamped_count = _clamp_limit_token(comma_match.group("count"))
        offset_tok = comma_match.group("offset")
        prepared = f"{cleaned[:comma_match.start()]}LIMIT {offset_tok}, {clamped_count}"
        return prepared, safe_params

    offset_match = _LIMIT_OFFSET_RE.search(cleaned)
    if offset_match is not None:
        clamped_count = _clamp_limit_token(offset_match.group("count"))
        offset_tok = offset_match.group("offset")
        suffix = (
            f"LIMIT {clamped_count} OFFSET {offset_tok}"
            if offset_tok is not None
            else f"LIMIT {clamped_count}"
        )
        prepared = f"{cleaned[:offset_match.start()]}{suffix}"
        return prepared, safe_params

    return f"{cleaned} LIMIT {max_rows}", safe_params


def build_doris_url(settings: Settings) -> URL:
    """Build a safe SQLAlchemy URL for Apache Doris FE using utf8mb4."""
    return URL.create(
        drivername="mysql+pymysql",
        username=settings.doris_user,
        password=settings.doris_password,
        host=settings.doris_host,
        port=settings.doris_port,
        database=settings.doris_database,
        query={"charset": "utf8mb4"},
    )


def _parse_json_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(item) for item in raw if str(item).strip()]
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    return [str(item) for item in parsed if str(item).strip()]
            except json.JSONDecodeError:
                pass
        return [part.strip() for part in stripped.split(",") if part.strip()]
    return [str(raw)]


def _normalize_layer(raw: Any) -> PipelineLayer:
    val = str(raw or "ODS").strip().upper()
    if val in _VALID_LAYERS:
        return cast(PipelineLayer, val)
    return "ODS"


def _normalize_asset_status(raw: Any) -> AssetStatus:
    val = str(raw or "healthy").strip().lower()
    if val in _VALID_STATUSES:
        return cast(AssetStatus, val)
    return "degraded"


def _normalize_severity(raw: Any) -> IncidentSeverity:
    val = str(raw or "medium").strip().lower()
    if val in _VALID_SEVERITIES:
        return cast(IncidentSeverity, val)
    return "medium"


def _parse_datetime(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw
    return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))


class DorisRepository:
    """Read-only Apache Doris repository adapter using parameterized SELECT queries."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        engine: Engine | None = None,
        table_map: Mapping[str, str] | None = None,
    ) -> None:
        self._settings = settings if settings is not None else Settings()
        self._query_timeout_sec = self._settings.doris_query_timeout_sec
        self._max_rows = self._settings.doris_max_rows

        merged_tables = dict(DEFAULT_DORIS_TABLES)
        if table_map is not None:
            for logical_name, physical_name in table_map.items():
                if logical_name not in DEFAULT_DORIS_TABLES:
                    raise KeyError(f"Unknown logical Doris table key: {logical_name!r}")
                merged_tables[logical_name] = physical_name
        self._tables: dict[str, str] = {
            k: _validate_identifier(v) for k, v in merged_tables.items()
        }

        self._owns_engine = engine is None
        self._engine: Engine = (
            engine
            if engine is not None
            else create_engine(build_doris_url(self._settings), pool_pre_ping=True)
        )

    @property
    def table_map(self) -> dict[str, str]:
        """Return a copy of the logical-to-physical Doris table mapping."""
        return dict(self._tables)

    def dispose(self) -> None:
        """Close pooled connections if this repository owns the SQLAlchemy engine."""
        if self._owns_engine:
            self._engine.dispose()

    def _execute_read_only(
        self,
        sql: str,
        params: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a validated read-only SQL query with timeout and row cap."""
        prepared_sql, safe_params = validate_and_prepare_read_only_sql(
            sql,
            max_rows=self._max_rows,
            params=params,
        )
        with self._engine.connect() as conn:
            if conn.dialect.name == "mysql":
                conn.execute(
                    text("SET SESSION query_timeout = :timeout"),
                    {"timeout": self._query_timeout_sec},
                )
            result = conn.execute(text(prepared_sql), safe_params)
            return [dict(row) for row in result.mappings().all()]

    def list_incidents(self, status: str | None = None) -> list[IncidentSummary]:
        table = self._tables["incidents"]
        params: dict[str, Any] = {"limit": self._max_rows}
        where_clause = ""
        if status is not None and status.strip():
            where_clause = " WHERE LOWER(status) = LOWER(:status)"
            params["status"] = status.strip()

        rows = self._execute_read_only(
            f"SELECT evidence_id, incident_id, title, severity, status, layer, "
            f"root_table, business_domain, detected_at, run_date, "
            f"blast_radius_count, impacted_reports "
            f"FROM {table}{where_clause} ORDER BY detected_at DESC LIMIT :limit",
            params,
        )
        return [
            IncidentSummary(
                evidence_id=str(row.get("evidence_id") or f"EV-INC-{row['incident_id']}"),
                incident_id=str(row["incident_id"]),
                title=str(row["title"]),
                severity=_normalize_severity(row.get("severity")),
                status=str(row.get("status", "open")),
                layer=_normalize_layer(row.get("layer")),
                root_table=str(row["root_table"]),
                business_domain=str(row.get("business_domain", "")),
                detected_at=_parse_datetime(row["detected_at"]),
                run_date=str(row["run_date"]),
                blast_radius_count=int(row.get("blast_radius_count") or 0),
                impacted_reports=_parse_json_list(row.get("impacted_reports")),
            )
            for row in rows
        ]

    def get_incident_details(self, incident_id: str) -> IncidentDetail | None:
        table = self._tables["incidents"]
        rows = self._execute_read_only(
            f"SELECT evidence_id, incident_id, title, description, severity, status, layer, "
            f"root_table, business_domain, detected_at, run_date, job_id, primary_metric, "
            f"error_signature, blast_radius_count, impacted_reports "
            f"FROM {table} WHERE UPPER(incident_id) = UPPER(:incident_id) LIMIT 1",
            {"incident_id": incident_id.strip()},
        )
        if not rows:
            return None
        row = rows[0]
        return IncidentDetail(
            evidence_id=str(row.get("evidence_id") or f"EV-INC-{row['incident_id']}"),
            incident_id=str(row["incident_id"]),
            title=str(row["title"]),
            description=str(row.get("description", "")),
            severity=_normalize_severity(row.get("severity")),
            status=str(row.get("status", "open")),
            layer=_normalize_layer(row.get("layer")),
            root_table=str(row["root_table"]),
            business_domain=str(row.get("business_domain", "")),
            detected_at=_parse_datetime(row["detected_at"]),
            run_date=str(row["run_date"]),
            job_id=str(row.get("job_id", "")),
            primary_metric=str(row.get("primary_metric", "row_count")),
            error_signature=str(row.get("error_signature", "")),
            blast_radius_count=int(row.get("blast_radius_count") or 0),
            impacted_reports=_parse_json_list(row.get("impacted_reports")),
        )

    def get_failed_checks(self, incident_id: str) -> list[FailedCheckRecord]:
        table = self._tables["check_results"]
        rows = self._execute_read_only(
            f"SELECT evidence_id, check_id, incident_id, table_name, check_name, check_engine, "
            f"status, severity, observed_value, expected_threshold, executed_at, details "
            f"FROM {table} WHERE UPPER(incident_id) = UPPER(:incident_id) "
            f"ORDER BY executed_at ASC LIMIT :limit",
            {"incident_id": incident_id.strip(), "limit": self._max_rows},
        )
        return [
            FailedCheckRecord(
                evidence_id=str(row.get("evidence_id") or f"EV-CHK-{row['check_id']}"),
                check_id=str(row["check_id"]),
                incident_id=str(row["incident_id"]),
                table_name=str(row["table_name"]),
                check_name=str(row["check_name"]),
                check_engine=str(row.get("check_engine", "soda")),
                status=str(row.get("status", "failed")),
                severity=str(row.get("severity", "medium")),
                observed_value=str(row.get("observed_value", "")),
                expected_threshold=str(row.get("expected_threshold", "")),
                executed_at=_parse_datetime(row["executed_at"]),
                details=str(row.get("details", "")),
            )
            for row in rows
        ]

    def get_metric_history(
        self,
        table_name: str,
        metric_name: str,
        days: int = 90,
    ) -> list[MetricPoint]:
        if days <= 0:
            return []
        table = self._tables["metric_values"]
        capped_days = min(days, self._max_rows)
        rows = self._execute_read_only(
            f"SELECT evidence_id, table_name, metric_name, unit, metric_date, weekday, "
            f"value, expected_median, mad, lower_bound, upper_bound, is_anomaly "
            f"FROM {table} "
            f"WHERE UPPER(table_name) = UPPER(:table_name) "
            f"AND LOWER(metric_name) = LOWER(:metric_name) "
            f"ORDER BY metric_date DESC LIMIT :limit",
            {
                "table_name": table_name.strip(),
                "metric_name": metric_name.strip(),
                "limit": capped_days,
            },
        )
        points = [
            MetricPoint(
                evidence_id=str(row["evidence_id"]) if row.get("evidence_id") else None,
                table_name=str(row.get("table_name", table_name)),
                metric_name=str(row.get("metric_name", metric_name)),
                unit=str(row.get("unit", "")),
                metric_date=str(row["metric_date"]),
                weekday=str(row.get("weekday", "")),
                value=float(row["value"]),
                expected_median=float(row["expected_median"]),
                mad=float(row["mad"]),
                lower_bound=float(row["lower_bound"]),
                upper_bound=float(row["upper_bound"]),
                is_anomaly=bool(row.get("is_anomaly", False)),
            )
            for row in rows
        ]
        points.sort(key=lambda p: p.metric_date)
        return points

    def get_airflow_logs(
        self,
        job_id: str,
        run_date: str,
    ) -> list[AirflowLogExcerpt]:
        table = self._tables["airflow_logs"]
        rows = self._execute_read_only(
            f"SELECT evidence_id, job_id, incident_id, run_date, task_status, attempt_number, "
            f"started_at, ended_at, duration_sec, error_code, log_excerpt "
            f"FROM {table} "
            f"WHERE LOWER(job_id) = LOWER(:job_id) AND run_date = :run_date "
            f"ORDER BY attempt_number ASC LIMIT :limit",
            {"job_id": job_id.strip(), "run_date": run_date.strip(), "limit": self._max_rows},
        )
        return [
            AirflowLogExcerpt(
                evidence_id=str(
                    row.get("evidence_id") or f"EV-LOG-{job_id}-{run_date}-{row['attempt_number']}"
                ),
                job_id=str(row["job_id"]),
                incident_id=str(row["incident_id"]) if row.get("incident_id") else None,
                run_date=str(row["run_date"]),
                task_status=str(row.get("task_status", "unknown")),
                attempt_number=int(row.get("attempt_number") or 1),
                started_at=_parse_datetime(row["started_at"]) if row.get("started_at") else None,
                ended_at=_parse_datetime(row["ended_at"]) if row.get("ended_at") else None,
                duration_sec=(
                    float(row["duration_sec"]) if row.get("duration_sec") is not None else None
                ),
                error_code=str(row["error_code"]) if row.get("error_code") else None,
                log_excerpt=str(row.get("log_excerpt", "")),
            )
            for row in rows
        ]

    def get_lineage(self, table_name: str) -> LineageGraph:
        edges_table = self._tables["lineage_edges"]
        meta_table = self._tables["metadata"]
        root_clean = table_name.strip()

        edge_rows = self._execute_read_only(
            f"SELECT source_asset, target_asset, job_name FROM {edges_table} LIMIT :limit",
            {"limit": self._max_rows},
        )
        all_edges = [
            LineageEdge(
                source=str(r["source_asset"]),
                target=str(r["target_asset"]),
                job_name=str(r.get("job_name", "")),
            )
            for r in edge_rows
        ]

        # Resolve canonical casing from edges or metadata.
        name_lookup: dict[str, str] = {}
        for edge in all_edges:
            name_lookup[edge.source.lower()] = edge.source
            name_lookup[edge.target.lower()] = edge.target

        meta_rows = self._execute_read_only(
            f"SELECT table_name, layer, status, owner, criticality, domain, lineage_complete "
            f"FROM {meta_table} LIMIT :limit",
            {"limit": self._max_rows},
        )
        meta_by_id: dict[str, dict[str, Any]] = {}
        for r in meta_rows:
            tname = str(r["table_name"])
            name_lookup[tname.lower()] = tname
            meta_by_id[tname] = r

        canonical_id = name_lookup.get(root_clean.lower())
        if canonical_id is None:
            return LineageGraph(
                evidence_id=build_lineage_evidence_id("EV-LIN", root_clean),
                root_table=root_clean,
                lineage_complete=False,
            )

        upstream_adj: dict[str, list[str]] = {}
        downstream_adj: dict[str, list[str]] = {}
        undirected_adj: dict[str, list[str]] = {}
        for edge in all_edges:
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

        nodes: list[LineageNode] = []
        nodes_by_id: dict[str, LineageNode] = {}
        for nid in component_ids:
            meta = meta_by_id.get(nid, {})
            node = LineageNode(
                id=nid,
                name=nid,
                layer=_normalize_layer(meta.get("layer")),
                status=_normalize_asset_status(meta.get("status", "healthy")),
                owner=str(meta.get("owner", "")),
                criticality=str(meta.get("criticality", "medium")),
                domain=str(meta.get("domain", "")),
                lineage_complete=bool(meta.get("lineage_complete", True)),
            )
            nodes.append(node)
            nodes_by_id[nid] = node
        nodes.sort(key=lambda n: (_LAYER_ORDER[n.layer], n.id))

        edges = [
            edge
            for edge in all_edges
            if edge.source in component_ids and edge.target in component_ids
        ]

        root_meta = meta_by_id.get(canonical_id, {})
        root_complete = bool(root_meta.get("lineage_complete", True)) and len(edges) > 0
        impacted_reports = sorted(
            nid
            for nid in downstream_ids
            if nid in nodes_by_id
            and nodes_by_id[nid].layer == "REPORT"
            and nodes_by_id[nid].status != "healthy"
        )

        return LineageGraph(
            evidence_id=build_lineage_evidence_id("EV-LIN", canonical_id),
            root_table=canonical_id,
            lineage_complete=root_complete,
            nodes=nodes,
            edges=edges,
            upstream_tables=sorted(upstream_ids),
            downstream_tables=sorted(downstream_ids),
            impacted_reports=impacted_reports,
        )

    def get_business_rules(self, table_name: str) -> list[BusinessRule]:
        table = self._tables["metadata"]
        rows = self._execute_read_only(
            f"SELECT evidence_id, rule_id, table_name, owner, domain, sla_time_eet, "
            f"criticality, rule_type, tolerance_description, escalation_channel "
            f"FROM {table} WHERE UPPER(table_name) = UPPER(:table_name) LIMIT :limit",
            {"table_name": table_name.strip(), "limit": self._max_rows},
        )
        return [
            BusinessRule(
                evidence_id=str(row.get("evidence_id") or f"EV-RUL-{row['rule_id']}"),
                rule_id=str(row["rule_id"]),
                table_name=str(row["table_name"]),
                owner=str(row.get("owner", "")),
                domain=str(row.get("domain", "")),
                sla_time_eet=str(row["sla_time_eet"]) if row.get("sla_time_eet") else None,
                criticality=str(row.get("criticality", "medium")),
                rule_type=str(row.get("rule_type", "general")),
                tolerance_description=str(row.get("tolerance_description", "")),
                escalation_channel=str(row.get("escalation_channel", "")),
            )
            for row in rows
        ]

    def get_similar_past_incidents(
        self,
        error_signature: str,
        table_name: str,
    ) -> list[HistoricalIncident]:
        table = self._tables["incident_feedback"]
        rows = self._execute_read_only(
            f"SELECT evidence_id, historical_incident_id, table_name, related_tables, "
            f"error_signature, resolved_at, root_cause, verified_fix, "
            f"resolution_time_minutes, prevention_action "
            f"FROM {table} ORDER BY resolved_at DESC LIMIT :limit",
            {"limit": self._max_rows},
        )
        scored: list[tuple[float, HistoricalIncident]] = []
        for row in rows:
            record = HistoricalIncident(
                evidence_id=str(
                    row.get("evidence_id") or f"EV-HIS-{row['historical_incident_id']}"
                ),
                historical_incident_id=str(row["historical_incident_id"]),
                table_name=str(row["table_name"]),
                related_tables=_parse_json_list(row.get("related_tables")),
                error_signature=str(row.get("error_signature", "")),
                resolved_at=str(row.get("resolved_at", "")),
                root_cause=str(row.get("root_cause", "")),
                verified_fix=str(row.get("verified_fix", "")),
                resolution_time_minutes=(
                    int(row["resolution_time_minutes"])
                    if row.get("resolution_time_minutes") is not None
                    else None
                ),
                prevention_action=(
                    str(row["prevention_action"]) if row.get("prevention_action") else None
                ),
            )
            score = score_historical_incident(record, error_signature, table_name)
            if score >= 0.25:
                scored.append((score, record.model_copy(update={"similarity_score": score})))
        scored.sort(key=lambda pair: (-pair[0], pair[1].resolved_at))
        return [item for _, item in scored]
