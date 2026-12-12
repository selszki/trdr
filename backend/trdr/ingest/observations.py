"""Provider fetch -> normalized observation -> append-only store."""

from __future__ import annotations

from typing import Any, Iterable

from trdr.contracts import Observation
from trdr.sources.fred import FredSource, normalize_fred_observations
from trdr.sources.sec import (
    SecCompanyFactsSource,
    companyfacts_url,
    normalize_companyfacts,
)
from trdr.store import ObservationStore


def ingest_normalized_rows(
    store: ObservationStore,
    *,
    provider: str,
    source_id: str,
    source_url: str,
    payload: dict[str, Any],
    rows: Iterable[dict[str, Any]],
    instrument_id: str,
    retrieved_at: Any,
    ingested_at: Any,
) -> int:
    """Store one fetched payload and its normalized observations.

    The snapshot's whole-response hash must match every row, so a normalizer
    cannot accidentally attach observations to a different source payload.
    Returns the number of rows processed; re-ingesting an identical payload is
    idempotent through the store's unique constraints.
    """

    if not provider or not source_id or not instrument_id:
        raise ValueError("provider, source_id and instrument_id are required")
    snapshot = store.add_snapshot(
        provider, source_id, source_url, payload, retrieved_at
    )
    processed = 0
    for row in rows:
        observation = Observation.model_validate(row)
        if (observation.provider, observation.payload_hash) != (
            snapshot.provider,
            snapshot.payload_hash,
        ):
            raise ValueError(
                "normalized observation provenance does not match its snapshot"
            )
        store.add_observation(
            instrument_id, observation, snapshot.id, ingested_at
        )
        processed += 1
    return processed


def ingest_fred(
    store: ObservationStore,
    source: FredSource,
    series_id: str,
    instrument_id: str,
    *,
    unit: str = "unspecified",
    retrieved_at: Any,
    ingested_at: Any,
    source_url: str | None = None,
) -> int:
    payload = source.fetch(series_id)
    rows = normalize_fred_observations(payload, series_id, unit=unit)
    url = source_url or (
        rows[0]["source_url"]
        if rows
        else f"https://fred.stlouisfed.org/series/{series_id}"
    )
    return ingest_normalized_rows(
        store,
        provider="fred",
        source_id=f"fred:{series_id}",
        source_url=url,
        payload=payload,
        rows=rows,
        instrument_id=instrument_id,
        retrieved_at=retrieved_at,
        ingested_at=ingested_at,
    )


def ingest_sec(
    store: ObservationStore,
    source: SecCompanyFactsSource,
    cik: int | str,
    instrument_id: str,
    *,
    taxonomy: str,
    tag: str,
    unit: str,
    retrieved_at: Any,
    ingested_at: Any,
) -> int:
    payload = source.fetch(cik)
    rows = normalize_companyfacts(
        payload, taxonomy=taxonomy, tag=tag, unit=unit
    )
    cik_number = int(cik)
    return ingest_normalized_rows(
        store,
        provider="sec",
        source_id=f"sec:{cik_number:010d}",
        source_url=companyfacts_url(cik_number),
        payload=payload,
        rows=rows,
        instrument_id=instrument_id,
        retrieved_at=retrieved_at,
        ingested_at=ingested_at,
    )
