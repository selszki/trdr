"""Bridge stored observations into verification and risk evidence.

Evidence IDs are the source IDs of point-in-time observations, so a proposal's
claims can be grounded against the exact stored records.
"""

from __future__ import annotations

from datetime import datetime

from trdr.decisions import Evidence
from trdr.store import ObservationStore
from trdr.verify import EvidenceRecord


def verification_evidence(
    store: ObservationStore, instrument_id: str, as_of: datetime
) -> dict[str, EvidenceRecord]:
    records: dict[str, EvidenceRecord] = {}
    for observation in store.as_of(instrument_id, as_of):
        records[observation.source_id] = EvidenceRecord(
            evidence_id=observation.source_id,
            value=observation.value,
            available_at=observation.available_at,
            source_url=observation.source_url,
        )
    return records


def risk_evidence(
    store: ObservationStore, instrument_id: str, as_of: datetime
) -> dict[str, Evidence]:
    evidence: dict[str, Evidence] = {}
    for observation in store.as_of(instrument_id, as_of):
        evidence[observation.source_id] = Evidence(
            evidence_id=observation.source_id,
            source_url=observation.source_url,
            source_hash=observation.payload_hash,
            label=observation.label,
            claim=f"{observation.metric} {observation.value} {observation.unit}",
            published_at=observation.published_at or observation.available_at,
            available_at=observation.available_at,
            ingested_at=as_of,
        )
    return evidence
