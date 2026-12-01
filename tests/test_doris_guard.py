"""Security & behavioral tests for the strict read-only DorisRepository guard."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import create_engine, text

from dq_investigator.config import Settings
from dq_investigator.repositories.base import DataReliabilityRepository
from dq_investigator.repositories.doris_repo import (
    DorisRepository,
    ReadOnlyViolationError,
    build_doris_url,
    validate_and_prepare_read_only_sql,
)


@pytest.mark.parametrize(
    "malicious_sql",
    [
        "DELETE FROM DQ_INCIDENTS",
        "DELETE FROM DQ_INCIDENTS WHERE incident_id = 'INC-2026-001'",
        "ALTER TABLE DQ_INCIDENTS ADD COLUMN hacked INT",
        "DROP TABLE DQ_INCIDENTS",
        "TRUNCATE TABLE DQ_CHECK_RESULTS",
        "INSERT INTO DQ_INCIDENTS (incident_id) VALUES ('INC-999')",
        "UPDATE DQ_INCIDENTS SET status = 'closed'",
        "CREATE TABLE evil_table (id INT)",
        "GRANT ALL PRIVILEGES ON dq_platform.* TO 'evil'@'%'",
        "REVOKE SELECT ON DQ_INCIDENTS FROM 'dq_readonly'",
        "SET SESSION query_timeout = 999999",
        "USE mysql",
        "SELECT 1; DROP TABLE DQ_INCIDENTS",
        "SELECT * FROM DQ_INCIDENTS; DELETE FROM DQ_INCIDENTS",
        "SELECT 1; SELECT 2",
        "SELECT * FROM DQ_INCIDENTS /* harmless */ ; TRUNCATE TABLE x",
        "/*!50000 DROP TABLE DQ_INCIDENTS */ SELECT 1",
        "WITH cte AS (SELECT 1) DELETE FROM DQ_INCIDENTS",
        "SELECT * FROM DQ_INCIDENTS FOR UPDATE",
        "SELECT * FROM DQ_INCIDENTS INTO OUTFILE '/tmp/dump.csv'",
        "SELECT * FROM DQ_INCIDENTS /* unclosed comment",
        "SELECT * FROM DQ_INCIDENTS LIMIT -10",
        "   ",
        "-- only a comment",
    ],
)
def test_read_only_guard_blocks_ddl_dml_and_stacked_queries(malicious_sql: str) -> None:
    with pytest.raises(ReadOnlyViolationError):
        validate_and_prepare_read_only_sql(malicious_sql, max_rows=500)


def test_read_only_guard_enforces_limit_and_clamps_oversized_limits() -> None:
    # Missing LIMIT -> appended automatically.
    sql_no_limit, params = validate_and_prepare_read_only_sql(
        "SELECT incident_id FROM DQ_INCIDENTS ORDER BY detected_at DESC",
        max_rows=500,
    )
    assert sql_no_limit.endswith("LIMIT 500")
    assert params == {}

    # Trailing semicolon and comments are stripped safely before appending LIMIT.
    sql_commented, _ = validate_and_prepare_read_only_sql(
        "-- fetch recent\nSELECT incident_id FROM DQ_INCIDENTS /* ok */;",
        max_rows=200,
    )
    assert sql_commented.endswith("LIMIT 200")
    assert ";" not in sql_commented

    # CTE query without outer LIMIT gets outer LIMIT appended.
    sql_cte, _ = validate_and_prepare_read_only_sql(
        "WITH recent AS (SELECT * FROM DQ_INCIDENTS LIMIT 10) SELECT * FROM recent",
        max_rows=100,
    )
    assert sql_cte.endswith("LIMIT 100")

    # Oversized literal LIMIT is clamped down.
    sql_clamped, _ = validate_and_prepare_read_only_sql(
        "SELECT * FROM DQ_INCIDENTS LIMIT 50000",
        max_rows=500,
    )
    assert sql_clamped.endswith("LIMIT 500")

    # MySQL-style LIMIT offset, count is clamped.
    sql_comma, _ = validate_and_prepare_read_only_sql(
        "SELECT * FROM DQ_INCIDENTS LIMIT 20, 9999",
        max_rows=250,
    )
    assert sql_comma.endswith("LIMIT 20, 250")

    # Named parameter LIMIT is clamped in params dict without mutating caller's dict.
    caller_params = {"limit": 10000, "status": "open"}
    sql_param, safe_params = validate_and_prepare_read_only_sql(
        "SELECT * FROM DQ_INCIDENTS WHERE status = :status LIMIT :limit",
        max_rows=500,
        params=caller_params,
    )
    assert sql_param.endswith("LIMIT :limit")
    assert safe_params["limit"] == 500
    assert caller_params["limit"] == 10000

    # Small valid LIMIT is preserved unchanged.
    sql_small, _ = validate_and_prepare_read_only_sql(
        "SELECT * FROM DQ_INCIDENTS LIMIT 15",
        max_rows=500,
    )
    assert sql_small.endswith("LIMIT 15")

    # Negative parameter LIMIT raises ReadOnlyViolationError.
    with pytest.raises(ReadOnlyViolationError):
        validate_and_prepare_read_only_sql(
            "SELECT * FROM DQ_INCIDENTS LIMIT :limit",
            max_rows=500,
            params={"limit": -1},
        )


def test_doris_url_uses_pymysql_port_9030_and_utf8mb4() -> None:
    settings = Settings(
        doris_host="doris-fe.internal",
        doris_port=9030,
        doris_user="dq_reader",
        doris_password="p@ss:word/123",
        doris_database="dq_prod",
    )
    url = build_doris_url(settings)
    assert url.drivername == "mysql+pymysql"
    assert url.host == "doris-fe.internal"
    assert url.port == 9030
    assert url.database == "dq_prod"
    assert url.query == {"charset": "utf8mb4"}


def test_doris_table_map_validation_and_protocol_conformance() -> None:
    engine = create_engine("sqlite:///:memory:")
    repo = DorisRepository(
        settings=Settings(doris_max_rows=250, doris_query_timeout_sec=12),
        engine=engine,
        table_map={"incidents": "dq_schema.CUSTOM_INCIDENTS"},
    )
    assert isinstance(repo, DataReliabilityRepository)
    assert repo.table_map["incidents"] == "dq_schema.CUSTOM_INCIDENTS"

    with pytest.raises(ReadOnlyViolationError):
        DorisRepository(
            engine=engine,
            table_map={"incidents": "DQ_INCIDENTS; DROP TABLE DQ_INCIDENTS"},
        )

    with pytest.raises(KeyError):
        DorisRepository(engine=engine, table_map={"unknown_table": "FOO"})


def test_doris_execute_read_only_sets_session_timeout_for_mysql_dialect() -> None:
    executed_statements: list[tuple[str, dict[str, Any]]] = []

    class _FakeResult:
        def mappings(self) -> _FakeResult:
            return self

        def all(self) -> list[dict[str, Any]]:
            return [{"ok": 1}]

    class _FakeDialect:
        name = "mysql"

    class _FakeConn:
        dialect = _FakeDialect()

        def __enter__(self) -> _FakeConn:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, stmt: Any, params: dict[str, Any]) -> _FakeResult:
            executed_statements.append((str(stmt), dict(params)))
            return _FakeResult()

    class _FakeEngine:
        def connect(self) -> _FakeConn:
            return _FakeConn()

        def dispose(self) -> None:
            return None

    repo = DorisRepository(
        settings=Settings(doris_query_timeout_sec=19, doris_max_rows=100),
        engine=_FakeEngine(),  # type: ignore[arg-type]
    )

    rows = repo._execute_read_only("SELECT 1 AS ok")
    assert rows == [{"ok": 1}]
    assert executed_statements[0] == ("SET SESSION query_timeout = :timeout", {"timeout": 19})
    assert executed_statements[1] == ("SELECT 1 AS ok LIMIT 100", {})

    # Prove _execute_read_only fails fast BEFORE touching the DB connection.
    executed_statements.clear()
    with pytest.raises(ReadOnlyViolationError):
        repo._execute_read_only("SELECT 1; DROP TABLE DQ_INCIDENTS")
    assert executed_statements == []


def test_doris_repository_end_to_end_queries_against_in_memory_db() -> None:
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE DQ_INCIDENTS (
                    evidence_id TEXT, incident_id TEXT, title TEXT, description TEXT,
                    severity TEXT, status TEXT, layer TEXT, root_table TEXT,
                    business_domain TEXT, detected_at TEXT, run_date TEXT, job_id TEXT,
                    primary_metric TEXT, error_signature TEXT, blast_radius_count INT,
                    impacted_reports TEXT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO DQ_INCIDENTS VALUES (
                    'EV-INC-2026-001', 'INC-2026-001', 'UTF-8 Overflow',
                    'Multi-byte Arabic overflow', 'high', 'open', 'STAGING',
                    'STG_CONTACT_CUSTOMER_NOTES', 'Contact', '2026-11-30T04:18:22Z',
                    '2026-11-30', 'dag_crm.load_notes', 'row_count',
                    'DATA_QUALITY_ERROR varchar utf8 arabic', 2,
                    '["RPT_CONTACT_CALLCENTER_DAILY"]'
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE DQ_CHECK_RESULTS (
                    evidence_id TEXT, check_id TEXT, incident_id TEXT, table_name TEXT,
                    check_name TEXT, check_engine TEXT, status TEXT, severity TEXT,
                    observed_value TEXT, expected_threshold TEXT, executed_at TEXT, details TEXT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO DQ_CHECK_RESULTS VALUES (
                    'EV-CHK-001', 'CHK-001', 'INC-2026-001', 'STG_CONTACT_CUSTOMER_NOTES',
                    'pre_etl_varchar_utf8_byte_length', 'pre_etl_schema', 'failed', 'high',
                    '412 bytes', '<= 255 bytes', '2026-11-30T04:16:05Z', 'Arabic overflow'
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE DQ_METRIC_VALUES (
                    evidence_id TEXT, table_name TEXT, metric_name TEXT, unit TEXT,
                    metric_date TEXT, weekday TEXT, value REAL, expected_median REAL,
                    mad REAL, lower_bound REAL, upper_bound REAL, is_anomaly INT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO DQ_METRIC_VALUES VALUES
                ('EV-MET-001', 'STG_CONTACT_CUSTOMER_NOTES', 'row_count', 'rows',
                 '2026-11-29', 'Sunday', 48100.0, 48000.0, 800.0, 45200.0, 50800.0, 0),
                ('EV-MET-001', 'STG_CONTACT_CUSTOMER_NOTES', 'row_count', 'rows',
                 '2026-11-30', 'Monday', 0.0, 48500.0, 750.0, 45875.0, 51125.0, 1)
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE DQ_AIRFLOW_LOG_EXCERPTS (
                    evidence_id TEXT, job_id TEXT, incident_id TEXT, run_date TEXT,
                    task_status TEXT, attempt_number INT, started_at TEXT, ended_at TEXT,
                    duration_sec REAL, error_code TEXT, log_excerpt TEXT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO DQ_AIRFLOW_LOG_EXCERPTS VALUES (
                    'EV-LOG-001', 'dag_crm.load_notes', 'INC-2026-001', '2026-11-30',
                    'failed', 1, '2026-11-30T04:15:00Z', '2026-11-30T04:17:48Z',
                    168.0, 'DATA_QUALITY_ERROR', 'length beyond limit: 255'
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE DQ_LINEAGE_EDGES (
                    source_asset TEXT, target_asset TEXT, job_name TEXT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO DQ_LINEAGE_EDGES VALUES
                ('SQLSRV_CRM.NOTES', 'STG_CONTACT_CUSTOMER_NOTES', 'dag_crm.load_notes'),
                ('STG_CONTACT_CUSTOMER_NOTES', 'RPT_CONTACT_CALLCENTER_DAILY', 'bi_refresh')
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE DQ_METADATA (
                    evidence_id TEXT, rule_id TEXT, table_name TEXT, layer TEXT, status TEXT,
                    owner TEXT, domain TEXT, sla_time_eet TEXT, criticality TEXT,
                    rule_type TEXT, tolerance_description TEXT, escalation_channel TEXT,
                    lineage_complete INT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO DQ_METADATA VALUES
                ('EV-RUL-001', 'RUL-001', 'STG_CONTACT_CUSTOMER_NOTES', 'STAGING', 'failed',
                 'CRM Data Engineering', 'Contact', '06:00 EET', 'high', 'schema_policy',
                 'UTF-8 bytes <= 255', '#data-reliability-contact', 1),
                ('EV-RUL-002', 'RUL-002', 'RPT_CONTACT_CALLCENTER_DAILY', 'REPORT', 'degraded',
                 'Call Center Ops', 'Contact', '07:00 EET', 'high', 'freshness',
                 'Daily SLA', '#data-reliability-contact', 1)
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE DQ_INCIDENT_FEEDBACK (
                    evidence_id TEXT, historical_incident_id TEXT, table_name TEXT,
                    related_tables TEXT, error_signature TEXT, resolved_at TEXT,
                    root_cause TEXT, verified_fix TEXT, resolution_time_minutes INT,
                    prevention_action TEXT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO DQ_INCIDENT_FEEDBACK VALUES (
                    'EV-HIS-001', 'INC-2025-114', 'STG_CONTACT_TICKET_COMMENTS',
                    '["STG_CONTACT_CUSTOMER_NOTES"]',
                    'DATA_QUALITY_ERROR varchar utf8 arabic', '2025-11-12',
                    'Arabic UTF-8 byte overflow', 'Widen to VARCHAR(2048)', 42,
                    'Add pre-ETL check'
                )
                """
            )
        )

    repo = DorisRepository(settings=Settings(doris_max_rows=50), engine=engine)

    incidents = repo.list_incidents(status="open")
    assert len(incidents) == 1
    assert incidents[0].incident_id == "INC-2026-001"

    detail = repo.get_incident_details("INC-2026-001")
    assert detail is not None
    assert detail.impacted_reports == ["RPT_CONTACT_CALLCENTER_DAILY"]

    checks = repo.get_failed_checks("INC-2026-001")
    assert len(checks) == 1
    assert checks[0].evidence_id == "EV-CHK-001"

    metrics = repo.get_metric_history("STG_CONTACT_CUSTOMER_NOTES", "row_count", days=30)
    assert [m.metric_date for m in metrics] == ["2026-11-29", "2026-11-30"]
    assert metrics[-1].is_anomaly is True

    logs = repo.get_airflow_logs("dag_crm.load_notes", "2026-11-30")
    assert len(logs) == 1
    assert logs[0].error_code == "DATA_QUALITY_ERROR"

    lineage = repo.get_lineage("STG_CONTACT_CUSTOMER_NOTES")
    assert lineage.lineage_complete is True
    assert lineage.upstream_tables == ["SQLSRV_CRM.NOTES"]
    assert lineage.downstream_tables == ["RPT_CONTACT_CALLCENTER_DAILY"]
    assert lineage.impacted_reports == ["RPT_CONTACT_CALLCENTER_DAILY"]

    rules = repo.get_business_rules("STG_CONTACT_CUSTOMER_NOTES")
    assert len(rules) == 1
    assert rules[0].evidence_id == "EV-RUL-001"

    past = repo.get_similar_past_incidents("varchar utf8 arabic", "STG_CONTACT_CUSTOMER_NOTES")
    assert len(past) == 1
    assert past[0].evidence_id == "EV-HIS-001"
