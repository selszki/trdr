"""Read-only sourced research, synthetic replay, and owner watchlist API."""

import json
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from importlib.resources import files

import psycopg
from fastapi import FastAPI, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict

from trdr.attribution import attribution_report
from trdr.costs import cost_report
from trdr.embedding import embedder_from_env
from trdr.jobs import JobQueue
from trdr.knowledge import KnowledgeStore
from trdr.knowledge_report import knowledge_report
from trdr.observability import configure_logging, new_request_id
from trdr.store import ObservationStore


LOGGER = logging.getLogger("trdr.api")


class HealthResponse(BaseModel):
    status: str
    database: str


class StatusResponse(BaseModel):
    kill_switch: bool
    open_orders: int
    open_incidents: int
    fills: int


class OrderModel(BaseModel):
    order_id: str
    client_order_id: str
    instrument_id: str
    symbol: str
    side: str
    quantity: str
    status: str
    filled_quantity: str
    average_price: str | None
    created_at: str
    updated_at: str


class OrdersResponse(BaseModel):
    orders: list[OrderModel]


class IncidentModel(BaseModel):
    incident_id: str
    kind: str
    severity: str
    detail: dict[str, Any]
    created_at: str
    resolved_at: str | None


class IncidentsResponse(BaseModel):
    incidents: list[IncidentModel]


class CostsResponse(BaseModel):
    since: str
    until: str
    fill_count: int
    notional: str
    fees: str
    slippage: str
    by_instrument: dict[str, str]


class AttributionRowModel(BaseModel):
    sleeve: str
    horizon: str
    fill_count: int
    notional: str
    fees: str
    slippage: str


class AttributionResponse(BaseModel):
    since: str
    until: str
    rows: list[AttributionRowModel]


class KnowledgeNoteModel(BaseModel):
    note_id: str
    instrument_id: str | None
    topic: str
    label: str
    evidence_ids: list[str]
    payload_hash: str
    available_at: str


class KnowledgeNotesResponse(BaseModel):
    notes: list[KnowledgeNoteModel]


class KnowledgeReportResponse(BaseModel):
    hypotheses: dict[str, int]
    experiments: dict[str, int]
    notes: int
    calibration_rows: int
    best_brier: str | None
    latest_note_at: str | None


class KillSwitchResponse(BaseModel):
    job_id: int
    action: str


class ObservationModel(BaseModel):
    schema_version: int
    metric: str
    value: str
    unit: str
    period_end: str
    available_at: str
    published_at: str | None
    source_url: str
    label: str
    provider: str
    source_id: str
    payload_hash: str
    metadata: dict[str, str]


class OverviewSeries(BaseModel):
    symbol: str | None = None
    series_id: str | None = None
    name: str
    observations: list[ObservationModel]


class OverviewResponse(BaseModel):
    as_of: str
    demo: bool
    company: OverviewSeries
    macro: OverviewSeries


class WatchlistCompany(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    identity_status: str
    instrument_id: str | None
    research_notes: list[Any]
    unresolved_questions: list[str]


class WatchlistResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    watch_only: bool
    companies: list[WatchlistCompany]


class KnowledgeSearchNoteModel(BaseModel):
    note_id: str
    instrument_id: str | None
    topic: str
    label: str
    body: str
    evidence_ids: list[str]
    payload_hash: str
    available_at: str
    similarity: float


class KnowledgeSearchResponse(BaseModel):
    query: str
    notes: list[KnowledgeSearchNoteModel]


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

    @api.get("/healthz", response_model=HealthResponse)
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

    owner_token = os.getenv("TRDR_OWNER_TOKEN")

    @api.post("/api/v1/kill-switch", response_model=KillSwitchResponse)
    def kill_switch(payload: dict, request: Request) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        if not owner_token:
            raise HTTPException(
                status_code=503, detail="Owner token is not configured"
            )
        supplied = request.headers.get("X-TRDR-Owner-Token", "")
        if not secrets.compare_digest(supplied, owner_token):
            raise HTTPException(status_code=401, detail="Invalid owner token")
        action = str(payload.get("action", "")).strip()
        reason = str(payload.get("reason", "")).strip()
        if action not in ("engage", "release") or not reason:
            raise HTTPException(
                status_code=422,
                detail="action must be engage or release and reason is required",
            )
        with psycopg.connect(database_dsn) as conn:
            queue = JobQueue(conn)
            job_id = queue.enqueue(
                "kill-switch",
                {"action": action, "reason": reason},
                actor="owner:api",
            )
            conn.commit()
        return {"job_id": job_id, "action": action}

    @api.get("/api/v1/overview", response_model=OverviewResponse)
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

    @api.get("/api/v1/watchlist", response_model=WatchlistResponse)
    def watchlist() -> dict:
        return json.loads(files("trdr").joinpath("watchlist.json").read_text())

    @api.get("/api/v1/replay")
    def replay() -> dict:
        from trdr.demo_replay import run_demo
        return run_demo()

    @api.get("/api/v1/status", response_model=StatusResponse)
    def status() -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        with psycopg.connect(database_dsn) as conn:
            kill = conn.execute(
                "SELECT engaged FROM kill_switch_state WHERE id = 1"
            ).fetchone()
            open_orders = conn.execute(
                """SELECT COUNT(*) FROM orders
                   WHERE status NOT IN ('filled', 'cancelled', 'rejected', 'expired')"""
            ).fetchone()[0]
            open_incidents = conn.execute(
                "SELECT COUNT(*) FROM incidents WHERE resolved_at IS NULL"
            ).fetchone()[0]
            fills = conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
        return {
            "kill_switch": True if kill is None else bool(kill[0]),
            "open_orders": open_orders,
            "open_incidents": open_incidents,
            "fills": fills,
        }

    @api.get("/api/v1/costs", response_model=CostsResponse)
    def costs(
        since: AwareDatetime | None = None, until: AwareDatetime | None = None
    ) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        point = until or datetime.now(timezone.utc)
        start = since or point - timedelta(days=1)
        if start > point:
            raise HTTPException(
                status_code=422, detail="since must not follow until"
            )
        with psycopg.connect(database_dsn) as conn:
            report = cost_report(conn, since=start, until=point)
        return {
            "since": start.isoformat(),
            "until": point.isoformat(),
            "fill_count": report.fill_count,
            "notional": str(report.notional),
            "fees": str(report.fees),
            "slippage": str(report.slippage),
            "by_instrument": {
                key: str(value) for key, value in report.by_instrument.items()
            },
        }

    @api.get("/api/v1/attribution", response_model=AttributionResponse)
    def attribution(
        since: AwareDatetime | None = None, until: AwareDatetime | None = None
    ) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        point = until or datetime.now(timezone.utc)
        start = since or point - timedelta(days=1)
        if start > point:
            raise HTTPException(
                status_code=422, detail="since must not follow until"
            )
        with psycopg.connect(database_dsn) as conn:
            rows = attribution_report(conn, since=start, until=point)
        return {
            "since": start.isoformat(),
            "until": point.isoformat(),
            "rows": [
                {
                    "sleeve": row.sleeve,
                    "horizon": row.horizon,
                    "fill_count": row.fill_count,
                    "notional": str(row.notional),
                    "fees": str(row.fees),
                    "slippage": str(row.slippage),
                }
                for row in rows
            ],
        }

    @api.get("/api/v1/knowledge/notes", response_model=KnowledgeNotesResponse)
    def knowledge_notes(
        instrument_id: str | None = None, limit: int = 50
    ) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        if not 1 <= limit <= 500:
            raise HTTPException(
                status_code=422, detail="limit must be between 1 and 500"
            )
        params: list[object] = []
        where = ""
        if instrument_id is not None:
            where = "WHERE instrument_id = %s"
            params.append(instrument_id)
        params.append(limit)
        query = f"""SELECT note_id, instrument_id, topic, label, evidence_ids,
                           payload_hash, available_at
                    FROM knowledge_notes
                    {where}
                    ORDER BY available_at DESC LIMIT %s"""
        with psycopg.connect(database_dsn) as conn:
            rows = conn.execute(query, params).fetchall()
        return {
            "notes": [
                {
                    "note_id": row[0],
                    "instrument_id": row[1],
                    "topic": row[2],
                    "label": row[3],
                    "evidence_ids": row[4],
                    "payload_hash": row[5],
                    "available_at": row[6].isoformat(),
                }
                for row in rows
            ]
        }

    @api.get(
        "/api/v1/knowledge/report", response_model=KnowledgeReportResponse
    )
    def knowledge_report_route() -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        with psycopg.connect(database_dsn) as conn:
            report = knowledge_report(conn)
        return {
            "hypotheses": report.hypotheses,
            "experiments": report.experiments,
            "notes": report.notes,
            "calibration_rows": report.calibration_rows,
            "best_brier": None
            if report.best_brier is None
            else str(report.best_brier),
            "latest_note_at": None
            if report.latest_note_at is None
            else report.latest_note_at.isoformat(),
        }

    @api.get(
        "/api/v1/knowledge/search", response_model=KnowledgeSearchResponse
    )
    def knowledge_search(q: str, limit: int = 10) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        if not q.strip():
            raise HTTPException(status_code=422, detail="q must be non-empty")
        if not 1 <= limit <= 50:
            raise HTTPException(
                status_code=422, detail="limit must be between 1 and 50"
            )
        vector = embedder_from_env().embed(q)
        with psycopg.connect(database_dsn) as conn:
            rows = KnowledgeStore(conn).search_notes(vector, limit=limit)
        return {
            "query": q,
            "notes": [
                {
                    **row,
                    "available_at": row["available_at"].isoformat(),
                }
                for row in rows
            ],
        }

    @api.get("/api/v1/orders", response_model=OrdersResponse)
    def orders(limit: int = 100) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        if not 1 <= limit <= 1000:
            raise HTTPException(
                status_code=422, detail="limit must be between 1 and 1000"
            )
        with psycopg.connect(database_dsn) as conn:
            rows = conn.execute(
                """SELECT order_id, client_order_id, instrument_id, symbol, side,
                          quantity, status, filled_quantity, average_price,
                          created_at, updated_at
                   FROM orders ORDER BY created_at DESC LIMIT %s""",
                (limit,),
            ).fetchall()
        return {
            "orders": [
                {
                    "order_id": row[0],
                    "client_order_id": row[1],
                    "instrument_id": row[2],
                    "symbol": row[3],
                    "side": row[4],
                    "quantity": str(row[5]),
                    "status": row[6],
                    "filled_quantity": str(row[7]),
                    "average_price": None if row[8] is None else str(row[8]),
                    "created_at": row[9].isoformat(),
                    "updated_at": row[10].isoformat(),
                }
                for row in rows
            ]
        }

    @api.get("/api/v1/incidents", response_model=IncidentsResponse)
    def incidents(limit: int = 100) -> dict:
        if not database_dsn:
            raise HTTPException(status_code=503, detail="Database not configured")
        if not 1 <= limit <= 1000:
            raise HTTPException(
                status_code=422, detail="limit must be between 1 and 1000"
            )
        with psycopg.connect(database_dsn) as conn:
            rows = conn.execute(
                """SELECT incident_id, kind, severity, detail, created_at, resolved_at
                   FROM incidents ORDER BY created_at DESC LIMIT %s""",
                (limit,),
            ).fetchall()
        return {
            "incidents": [
                {
                    "incident_id": row[0],
                    "kind": row[1],
                    "severity": row[2],
                    "detail": row[3],
                    "created_at": row[4].isoformat(),
                    "resolved_at": None if row[5] is None else row[5].isoformat(),
                }
                for row in rows
            ]
        }

    @api.get("/api/v1/replay/evidence/{evidence_id}")
    def replay_evidence(evidence_id: str) -> dict:
        from trdr.demo_replay import demo_evidence
        for record in demo_evidence():
            if record["evidence_id"] == evidence_id:
                return record
        raise HTTPException(status_code=404, detail="Replay evidence not found")

    return api


app = create_app()
