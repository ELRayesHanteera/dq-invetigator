"""PII & sensitive-data firewall and payload truncation for agent tool outputs."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

DEFAULT_MAX_CHARS = 8000
DEFAULT_MAX_LINES = 150
_TRUNCATION_MARKER = "... [TRUNCATED]"

_SENSITIVE_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "client_secret",
        "api_key",
        "apikey",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "auth_token",
        "authorization",
        "private_key",
        "credit_card",
        "card_number",
        "pan",
        "national_id",
        "ssn",
    }
)

# 1. Connection string / URL embedded credentials: scheme://user:secret@host
_URL_CREDENTIAL_RE = re.compile(
    r"(?i)([a-z][a-z0-9+.-]*:\/\/[^:\s/@]+):([^@\s/]+)@"
)

# 2. Bearer authorization tokens
_BEARER_TOKEN_RE = re.compile(
    r"(?i)\b(Bearer)\s+[A-Za-z0-9\-._~+/]+=*"
)

# 3. Password / token / secret query parameters and key=value / key: value pairs
_SECRET_KV_RE = re.compile(
    r"(?i)\b("
    r"password|passwd|pwd|token|access_token|refresh_token|id_token|"
    r"api_key|apikey|secret|client_secret|auth_token|private_key"
    r")\s*([=:])\s*(?:\"[^\"]*\"|'[^']*'|[^\s&;,\]\)\}'\"]+)"
)

# 4. Email addresses
_EMAIL_RE = re.compile(
    r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"
)

# 5. Credit card / PAN patterns (4x4 grouped, Amex 4-6-5 grouped, or 15-16 digit issuer prefixes)
_PAN_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])"
    r"(?:"
    r"\d{4}[-\s]\d{4}[-\s]\d{4}[-\s]\d{4}"
    r"|\d{4}[-\s]\d{6}[-\s]\d{5}"
    r"|4\d{12}(?:\d{3})?"
    r"|5[1-5]\d{14}"
    r"|3[47]\d{13}"
    r"|6(?:011|5\d{2})\d{12}"
    r")"
    r"(?![A-Za-z0-9_-]|\.\d)"
)

# 6. 14-digit national IDs (e.g., Egyptian National ID)
_NATIONAL_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_.,-])\d{14}(?![A-Za-z0-9_,-]|\.\d)"
)

# 7. Phone numbers (international +CC..., Egyptian mobile 01[0125]..., US/standard 3-3-4)
_PHONE_RE = re.compile(
    r"(?:"
    r"(?<!\w)\+\d{1,3}[\s.-]?(?:\(\d{1,4}\)[\s.-]?)?(?:\d[\s.-]?){7,12}\d(?!\w|\.\d)"
    r"|(?<![A-Za-z0-9_.-])01[0125][\s.-]?\d{4}[\s.-]?\d{4}(?![A-Za-z0-9_-]|\.\d)"
    r"|(?<![A-Za-z0-9_.-])\(\d{3}\)[\s.-]?\d{3}[\s.-]?\d{4}(?![A-Za-z0-9_-]|\.\d)"
    r"|(?<![A-Za-z0-9_.-])\d{3}[-\s.]\d{3}[-\s.]\d{4}(?![A-Za-z0-9_-]|\.\d)"
    r")"
)


def sanitize_text(
    text: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_lines: int = DEFAULT_MAX_LINES,
) -> str:
    """Redact PII/secrets from text and enforce line and character caps."""
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1.")
    if max_lines < 1:
        raise ValueError("max_lines must be >= 1.")

    redacted = _URL_CREDENTIAL_RE.sub(r"\1:[REDACTED_SECRET]@", text)
    redacted = _BEARER_TOKEN_RE.sub(r"\1 [REDACTED_SECRET]", redacted)
    redacted = _SECRET_KV_RE.sub(r"\1\2[REDACTED_SECRET]", redacted)
    redacted = _EMAIL_RE.sub("[REDACTED_EMAIL]", redacted)
    redacted = _PAN_RE.sub("[REDACTED_PAN]", redacted)
    redacted = _NATIONAL_ID_RE.sub("[REDACTED_ID]", redacted)
    redacted = _PHONE_RE.sub("[REDACTED_PHONE]", redacted)

    lines = redacted.splitlines()
    if len(lines) > max_lines:
        omitted = len(lines) - max_lines
        redacted = "\n".join(lines[:max_lines]) + f"\n... [TRUNCATED: {omitted} lines omitted]"

    if len(redacted) > max_chars:
        if max_chars <= len(_TRUNCATION_MARKER):
            redacted = redacted[:max_chars]
        else:
            cutoff = max_chars - len(_TRUNCATION_MARKER)
            redacted = redacted[:cutoff].rstrip() + _TRUNCATION_MARKER

    return redacted


def sanitize_payload(
    value: Any,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_lines: int = DEFAULT_MAX_LINES,
) -> Any:
    """Recursively sanitize dicts, lists, tuples, Pydantic models, and strings."""
    if isinstance(value, str):
        return sanitize_text(value, max_chars=max_chars, max_lines=max_lines)

    if isinstance(value, BaseModel):
        return sanitize_payload(
            value.model_dump(mode="json"),
            max_chars=max_chars,
            max_lines=max_lines,
        )

    if isinstance(value, Mapping):
        sanitized_dict: dict[Any, Any] = {}
        for key, item in value.items():
            key_norm = str(key).strip().lower()
            if (
                key_norm in _SENSITIVE_FIELD_NAMES
                and isinstance(item, str)
                and item.strip()
            ):
                sanitized_dict[key] = "[REDACTED_SECRET]"
            else:
                sanitized_dict[key] = sanitize_payload(
                    item,
                    max_chars=max_chars,
                    max_lines=max_lines,
                )
        return sanitized_dict

    if isinstance(value, list):
        return [
            sanitize_payload(item, max_chars=max_chars, max_lines=max_lines)
            for item in value
        ]

    if isinstance(value, tuple):
        return tuple(
            sanitize_payload(item, max_chars=max_chars, max_lines=max_lines)
            for item in value
        )

    return value
