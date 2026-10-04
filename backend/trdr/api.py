"""Read-only sourced research, synthetic replay, and owner watchlist API."""

import os
import json
from importlib.resources import files
from datetime import datetime, timezone

import psycopg
from fastapi import FastAPI, HTTPException
from pydantic import AwareDatetime

from trdr.store import ObservationStore


def create_app(dsn: str | None = None) -> FastAPI:
    api = FastAPI(title="trdr", version="0.1.0")
    database_dsn = dsn or os.getenv("TRDR_DATABASE_DSN")

    @api.get("/api/v1/overview")
    def overview(as_of: AwareDatetime | None = None) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        point = as_of or datetime.now(timezone.utc)
        with psycopg.connect(database_dsn) as conn:
            store = ObservationStore(conn)
            company = [item.model_dump(mode="json") for item in store.as_of("DEMO:COMPANY", point)]
            macro = [item.model_dump(mode="json") for item in store.as_of("DEMO:MACRO", point)]
        return {
            "as_of": point.isoformat(),
            "demo": True,
            "company": {
                "symbol": "DEMO",
                "name": "Synthetic Demo Company",
                "observations": company,
            },
            "macro": {
                "series_id": "DEMO_RATE",
                "name": "Synthetic Policy Rate",
                "observations": macro,
            },
        }

    @api.get("/api/v1/sources/{snapshot_id}")
    def source(snapshot_id: int) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        with psycopg.connect(database_dsn) as conn:
            try:
                snapshot = ObservationStore(conn).get_snapshot(snapshot_id)
            except KeyError:
                raise HTTPException(status_code=404, detail="Source not found") from None
        return {
            "id": snapshot.id,
            "provider": snapshot.provider,
            "source_id": snapshot.source_id,
            "source_url": snapshot.source_url,
            "payload_hash": snapshot.payload_hash,
            "payload": snapshot.payload,
            "retrieved_at": snapshot.retrieved_at.isoformat(),
        }

    @api.get("/api/v1/watchlist")
    def watchlist() -> dict:
        return json.loads(files("trdr").joinpath("watchlist.json").read_text())

    @api.get("/api/v1/replay")
    def replay() -> dict:
        from trdr.demo_replay import run_demo
        return run_demo()

    @api.get("/api/v1/replay/evidence/{evidence_id}")
    def replay_evidence(evidence_id: str) -> dict:
        from trdr.demo_replay import demo_evidence
        for record in demo_evidence():
            if record["evidence_id"] == evidence_id:
                return record
        raise HTTPException(status_code=404, detail="Replay evidence not found")

    return api


app = create_app()
