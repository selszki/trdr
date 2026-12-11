"""Read-only sourced research, synthetic replay, and owner watchlist API."""

import json
import logging
import os
import time
from datetime import datetime, timezone
from importlib.resources import files

import psycopg
from fastapi import FastAPI, HTTPException, Request
from pydantic import AwareDatetime

from trdr.observability import configure_logging, new_request_id
from trdr.store import ObservationStore


LOGGER = logging.getLogger("trdr.api")


def create_app(dsn: str | None = None) -> FastAPI:
    if os.getenv("TRDR_LOG_JSON") == "1":
        configure_logging()
    api = FastAPI(title="trdr", version="0.1.0")
    database_dsn = dsn or os.getenv("TRDR_DATABASE_DSN")

    @api.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or new_request_id()
        started = time.monotonic()
        try:
            response = await call_next(request)
        except Exception:
            LOGGER.exception(
                "request failed",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                },
            )
            raise
        response.headers["X-Request-ID"] = request_id
        LOGGER.info(
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
            },
        )
        return response

    @api.get("/healthz")
    def healthz() -> dict:
        if not database_dsn:
            return {"status": "degraded", "database": "unconfigured"}
        try:
            with psycopg.connect(database_dsn, connect_timeout=2) as conn:
                conn.execute("SELECT 1")
        except Exception:
            raise HTTPException(
                status_code=503, detail="database unavailable"
            ) from None
        return {"status": "ok", "database": "ok"}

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
