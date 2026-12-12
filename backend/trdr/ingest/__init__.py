"""Ingestion adapters that bind provider payloads to the point-in-time store."""

from trdr.ingest.observations import (
    ingest_fred,
    ingest_normalized_rows,
    ingest_sec,
)

__all__ = ["ingest_fred", "ingest_normalized_rows", "ingest_sec"]
