"""Per-run evidence ledger recording EV-* citations, payloads, and known assets."""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field


class EvidenceItem(BaseModel):
    """A single recorded piece of sanitized tool evidence referenced by an EV-* ID."""

    evidence_id: str
    tool_name: str
    title: str
    summary: str
    payload: dict[str, Any]
    captured_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class EvidenceLedger:
    """Tracks every verified EV-* evidence record and observed asset during a run."""

    def __init__(self) -> None:
        self._items: dict[str, EvidenceItem] = {}
        self._known_assets: set[str] = set()

    def record(
        self,
        evidence_id: str,
        tool_name: str,
        title: str,
        summary: str,
        payload: dict[str, Any],
    ) -> EvidenceItem:
        """Record a sanitized evidence item under its stable EV-* identifier."""
        cleaned_id = evidence_id.strip()
        if not cleaned_id or not cleaned_id.startswith("EV-"):
            raise ValueError(f"evidence_id must start with 'EV-', got {evidence_id!r}.")

        item = EvidenceItem(
            evidence_id=cleaned_id,
            tool_name=tool_name.strip(),
            title=title.strip(),
            summary=summary.strip(),
            payload=deepcopy(payload),
            captured_at=datetime.now(UTC),
        )
        self._items[cleaned_id] = item
        return item

    def register_assets(self, asset_names: Iterable[str]) -> None:
        """Register observed table or report names so the verifier can validate impact claims."""
        for name in asset_names:
            cleaned = name.strip()
            if cleaned:
                self._known_assets.add(cleaned)

    @property
    def valid_ids(self) -> set[str]:
        """Return the set of all EV-* IDs recorded in this investigation run."""
        return set(self._items.keys())

    @property
    def known_assets(self) -> set[str]:
        """Return the set of all observed table/report asset names for this run."""
        return set(self._known_assets)

    @property
    def items(self) -> dict[str, EvidenceItem]:
        """Return a shallow mapping of recorded EvidenceItem objects keyed by EV-* ID."""
        return dict(self._items)

    def to_evidence_map(self) -> dict[str, dict[str, Any]]:
        """Serialize all recorded evidence items into a JSON-ready EV-* keyed dictionary."""
        return {
            ev_id: item.model_dump(mode="json")
            for ev_id, item in self._items.items()
        }
