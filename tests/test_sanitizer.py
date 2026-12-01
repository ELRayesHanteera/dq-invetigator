"""Unit tests for the PII & sensitive-data sanitizer firewall."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from dq_investigator.tools.sanitizer import (
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_LINES,
    sanitize_payload,
    sanitize_text,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "data" / "fixtures"


class _SampleRecord(BaseModel):
    message: str
    count: int
    nested: dict[str, Any]


def test_sanitize_text_redacts_emails_phones_ids_pans_and_secrets() -> None:
    raw = (
        "Contact owner sara.elmasry@contact.eg or ops+alert@mylo-fin.com.\n"
        "Phones: +20 100 123 4567, 01012345678, 012-3456-7890, +1-415-555-2671, (415) 555-2671.\n"
        "National ID: 29805120101234 and second ID 30101012101234.\n"
        "Cards: 4111-1111-1111-1111, 4532 1234 5678 9012, 5123456789012345, 3782 822463 10005.\n"
        "Auth: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig\n"
        "URL: https://svc.local/load?user=etl&api_key=sk_live_98765&password=Super!Pass&token=tok_1\n"
        "DSN: mysql+pymysql://dq_user:MySecretPw@doris.internal:9030/dq_platform"
    )

    cleaned = sanitize_text(raw)

    assert "sara.elmasry@contact.eg" not in cleaned
    assert "ops+alert@mylo-fin.com" not in cleaned
    assert cleaned.count("[REDACTED_EMAIL]") == 2

    phones = (
        "+20 100 123 4567",
        "01012345678",
        "012-3456-7890",
        "+1-415-555-2671",
        "(415) 555-2671",
    )
    for phone in phones:
        assert phone not in cleaned
    assert cleaned.count("[REDACTED_PHONE]") == 5

    assert "29805120101234" not in cleaned
    assert "30101012101234" not in cleaned
    assert cleaned.count("[REDACTED_ID]") == 2

    pans = (
        "4111-1111-1111-1111",
        "4532 1234 5678 9012",
        "5123456789012345",
        "3782 822463 10005",
    )
    for pan in pans:
        assert pan not in cleaned
    assert cleaned.count("[REDACTED_PAN]") == 4

    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "sk_live_98765" not in cleaned
    assert "Super!Pass" not in cleaned
    assert "tok_1" not in cleaned
    assert "MySecretPw" not in cleaned
    assert "mysql+pymysql://dq_user:[REDACTED_SECRET]@doris.internal:9030/dq_platform" in cleaned
    assert "Bearer [REDACTED_SECRET]" in cleaned


def test_sanitize_text_enforces_line_and_char_limits() -> None:
    many_lines = "\n".join(f"line-{i:03d}: INFO heartbeat ok" for i in range(220))
    capped_lines = sanitize_text(many_lines)
    assert "line-149: INFO heartbeat ok" in capped_lines
    assert "line-150: INFO heartbeat ok" not in capped_lines
    assert "70 lines omitted" in capped_lines
    assert len(capped_lines.splitlines()) == DEFAULT_MAX_LINES + 1

    huge_text = "A" * 12000
    capped_chars = sanitize_text(huge_text)
    assert len(capped_chars) <= DEFAULT_MAX_CHARS
    assert capped_chars.endswith("... [TRUNCATED]")

    tiny = sanitize_text("0123456789abcdef", max_chars=8)
    assert len(tiny) <= 8

    with pytest.raises(ValueError, match="max_chars"):
        sanitize_text("ok", max_chars=0)
    with pytest.raises(ValueError, match="max_lines"):
        sanitize_text("ok", max_lines=0)


def test_sanitize_payload_recursive_structures_and_sensitive_keys() -> None:
    model = _SampleRecord(
        message="Failed for user alice@example.com with card 4111-1111-1111-1111",
        count=42,
        nested={
            "password": "plain-password-value",
            "api_key": "raw-api-key",
            "items": ["01099887766", ("29901011234567", 123, True, None)],
            "input_tokens": 512,
        },
    )

    sanitized = sanitize_payload(model)
    assert isinstance(sanitized, dict)
    assert sanitized["message"] == "Failed for user [REDACTED_EMAIL] with card [REDACTED_PAN]"
    assert sanitized["count"] == 42
    assert sanitized["nested"]["password"] == "[REDACTED_SECRET]"
    assert sanitized["nested"]["api_key"] == "[REDACTED_SECRET]"
    assert sanitized["nested"]["input_tokens"] == 512
    assert sanitized["nested"]["items"][0] == "[REDACTED_PHONE]"
    assert sanitized["nested"]["items"][1] == ["[REDACTED_ID]", 123, True, None]

    # Tuple preservation for direct Python tuples
    raw_tuple = ("ops@company.com", 7, False)
    sanitized_tuple = sanitize_payload(raw_tuple)
    assert sanitized_tuple == ("[REDACTED_EMAIL]", 7, False)


def test_sanitize_payload_has_zero_false_positives_on_all_fixtures() -> None:
    fixture_files = [
        "incidents.json",
        "checks.json",
        "metrics.json",
        "airflow_logs.json",
        "lineage.json",
        "business_rules.json",
        "past_incidents.json",
    ]
    for filename in fixture_files:
        raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
        sanitized = sanitize_payload(raw)
        serialized = json.dumps(sanitized, ensure_ascii=False)
        assert "[REDACTED_" not in serialized, f"False-positive redaction in {filename}"
        assert "[TRUNCATED" not in serialized, f"Unexpected truncation in {filename}"
        assert sanitized == raw, f"Sanitizer altered clean fixture data in {filename}"
