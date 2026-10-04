"""Append-only source and observation storage with point-in-time reads."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from trdr.contracts import Observation


@dataclass(frozen=True)
class SourceSnapshot:
    id: int
    provider: str
    source_id: str
    source_url: str
    payload_hash: str
    payload: dict[str, Any]
    retrieved_at: datetime


class ObservationStore:
    def __init__(self, conn: Connection):
        self.conn = conn

    def add_snapshot(
        self,
        provider: str,
        source_id: str,
        source_url: str,
        payload: dict[str, Any],
        retrieved_at: datetime,
    ) -> SourceSnapshot:
        if retrieved_at.utcoffset() is None:
            raise ValueError("retrieved_at must have a timezone")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        row = self.conn.execute(
            """INSERT INTO source_snapshots
               (provider, source_id, source_url, payload_hash, payload, retrieved_at)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (provider, source_id, payload_hash) DO NOTHING
               RETURNING id""",
            (provider, source_id, source_url, payload_hash, Jsonb(payload), retrieved_at),
        ).fetchone()
        if row is None:
            row = self.conn.execute(
                """SELECT id FROM source_snapshots
                   WHERE provider = %s AND source_id = %s AND payload_hash = %s""",
                (provider, source_id, payload_hash),
            ).fetchone()
        assert row is not None
        return self.get_snapshot(row[0])

    def get_snapshot(self, snapshot_id: int) -> SourceSnapshot:
        row = self.conn.execute(
            """SELECT id, provider, source_id, source_url, payload_hash, payload, retrieved_at
               FROM source_snapshots WHERE id = %s""",
            (snapshot_id,),
        ).fetchone()
        if row is None:
            raise KeyError(snapshot_id)
        return SourceSnapshot(*row)

    def add_observation(
        self,
        instrument_id: str,
        observation: Observation,
        snapshot_id: int,
        ingested_at: datetime,
    ) -> int:
        snapshot = self.get_snapshot(snapshot_id)
        if (snapshot.provider, snapshot.payload_hash) != (
            observation.provider,
            observation.payload_hash,
        ):
            raise ValueError("observation provenance does not match source snapshot")
        if ingested_at.utcoffset() is None:
            raise ValueError("ingested_at must have a timezone")
        if ingested_at < snapshot.retrieved_at:
            raise ValueError("observation cannot be ingested before snapshot is retrieved")
        row = self.conn.execute(
            """INSERT INTO observations
               (instrument_id, schema_version, metric, value, unit, period_end, published_at,
                available_at, ingested_at, source_url, label, provider, source_id,
                payload_hash, metadata, snapshot_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (instrument_id, metric, period_end, unit, source_id, payload_hash)
               DO NOTHING RETURNING id""",
            (
                instrument_id,
                observation.schema_version,
                observation.metric,
                observation.value,
                observation.unit,
                observation.period_end,
                observation.published_at,
                observation.available_at,
                ingested_at,
                observation.source_url,
                observation.label,
                observation.provider,
                observation.source_id,
                observation.payload_hash,
                Jsonb(observation.metadata),
                snapshot_id,
            ),
        ).fetchone()
        if row is None:
            row = self.conn.execute(
                """SELECT id FROM observations WHERE instrument_id = %s AND metric = %s
                   AND period_end = %s AND unit = %s AND source_id = %s AND payload_hash = %s""",
                (
                    instrument_id, observation.metric, observation.period_end,
                    observation.unit, observation.source_id, observation.payload_hash,
                ),
            ).fetchone()
        assert row is not None
        return row[0]

    def as_of(self, instrument_id: str, as_of: datetime) -> list[Observation]:
        if as_of.utcoffset() is None:
            raise ValueError("as_of must have a timezone")
        rows = self.conn.execute(
            """SELECT metric, value, unit, period_end, published_at, available_at,
                      source_url, label, provider, source_id, payload_hash, metadata,
                      schema_version
               FROM observations
               WHERE instrument_id = %s AND available_at <= %s AND ingested_at <= %s
               ORDER BY metric, period_end DESC, available_at DESC, ingested_at DESC, id DESC""",
            (instrument_id, as_of, as_of),
        ).fetchall()
        seen: set[tuple[str, object, str]] = set()
        result: list[Observation] = []
        for row in rows:
            key = (row[0], row[3], row[2])
            if key in seen:
                continue
            seen.add(key)
            result.append(Observation(
                schema_version=row[12],
                metric=row[0], value=row[1], unit=row[2], period_end=row[3],
                published_at=row[4], available_at=row[5], source_url=row[6],
                label=row[7], provider=row[8], source_id=row[9],
                payload_hash=row[10], metadata=row[11],
            ))
        return result
