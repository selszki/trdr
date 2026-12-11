"""Concrete job handlers that wire the queue to the adapters."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from trdr.backtest import BacktestConfig
from trdr.clock import Clock
from trdr.decisions import Instrument, PortfolioSnapshot
from trdr.llm import proposal_from_payload
from trdr.planner import plan_from_payload
from trdr.ingest.observations import ingest_normalized_rows
from trdr.jobs import Job
from trdr.marketdata import AlpacaDataClient, BarStore, ingest_bars
from trdr.sandbox import run_risk_gated_sandbox, sandbox_policy
from trdr.sources.apify import ingest_apify_companies, ingest_apify_mentions
from trdr.sources.congress import ingest_congress
from trdr.sources.form4 import ingest_form4_discovery, normalize_form4


def make_market_data_handlers(
    client: AlpacaDataClient, store: BarStore, clock: Clock
) -> dict[str, Any]:
    """Handlers for market-data job types."""

    def ingest_bars_handler(job: Job) -> dict[str, int]:
        payload = job.payload
        for name in ("instrument_id", "symbol", "timeframe", "feed", "start", "end"):
            if name not in payload:
                raise ValueError(f"ingest-bars payload missing {name}")
        inserted = ingest_bars(
            client,
            store,
            instrument_id=str(payload["instrument_id"]),
            symbol=str(payload["symbol"]),
            timeframe=str(payload["timeframe"]),
            feed=str(payload["feed"]),
            start=_parse_time(payload["start"], "start"),
            end=_parse_time(payload["end"], "end"),
            ingested_at=clock.now(),
        )
        return {"inserted": inserted}

    return {"ingest-bars": ingest_bars_handler}


def make_operations_handlers(reconciler: Any) -> dict[str, Any]:
    """Handlers for periodic operational jobs."""

    def reconcile_handler(job: Job) -> dict[str, Any]:
        report = reconciler.reconcile(actor=f"worker:{job.run_id}")
        return {
            "checked": report.checked,
            "updated": report.updated,
            "drift": list(report.drift),
            "paused": report.paused,
            "incident_id": report.incident_id,
        }

    return {"reconcile": reconcile_handler}


def make_altdata_handlers(
    *,
    store: Any,
    clock: Clock,
    form4_source: Any | None = None,
    submissions_source: Any | None = None,
    congress_source: Any | None = None,
    apify_client: Any | None = None,
    knowledge: Any | None = None,
) -> dict[str, Any]:
    """Handlers for Form 4, congressional disclosures and Apify actors."""

    handlers: dict[str, Any] = {}

    if form4_source is not None:

        def ingest_form4_handler(job: Job) -> dict[str, int]:
            payload = job.payload
            for name in ("url", "instrument_id", "filed_date"):
                if name not in payload:
                    raise ValueError(f"ingest-form4 payload missing {name}")
            filed = date.fromisoformat(str(payload["filed_date"]))
            xml = form4_source.fetch(str(payload["url"]))
            source_payload, rows = normalize_form4(
                xml,
                instrument_id=str(payload["instrument_id"]),
                filed_date=filed,
                source_url=str(payload["url"]),
                accession=payload.get("accession"),
            )
            now = clock.now()
            inserted = ingest_normalized_rows(
                store,
                provider="sec",
                source_id=f"sec:form4:{payload.get('accession') or payload['url']}",
                source_url=str(payload["url"]),
                payload=source_payload,
                rows=rows,
                instrument_id=str(payload["instrument_id"]),
                retrieved_at=now,
                ingested_at=now,
            )
            return {"inserted": inserted}

        handlers["ingest-form4"] = ingest_form4_handler

    if form4_source is not None and submissions_source is not None:

        def ingest_form4_discovery_handler(job: Job) -> dict[str, int]:
            payload = job.payload
            for name in ("cik", "instrument_id"):
                if name not in payload:
                    raise ValueError(
                        f"ingest-form4-discovery payload missing {name}"
                    )
            try:
                limit = int(payload.get("limit", 50))
            except (TypeError, ValueError):
                raise ValueError("limit must be an integer") from None
            if limit < 1:
                raise ValueError("limit must be positive")
            now = clock.now()
            inserted = ingest_form4_discovery(
                store,
                submissions_source,
                form4_source,
                cik=payload["cik"],
                instrument_id=str(payload["instrument_id"]),
                retrieved_at=now,
                ingested_at=now,
                limit=limit,
            )
            return {"inserted": inserted}

        handlers["ingest-form4-discovery"] = ingest_form4_discovery_handler

    if congress_source is not None:

        def ingest_congress_handler(job: Job) -> dict[str, int]:
            payload = job.payload
            if "instrument_id" not in payload:
                raise ValueError("ingest-congress payload missing instrument_id")
            now = clock.now()
            inserted = ingest_congress(
                store,
                congress_source,
                instrument_id=str(payload["instrument_id"]),
                chamber=str(payload.get("chamber", "house")),
                retrieved_at=now,
                ingested_at=now,
            )
            return {"inserted": inserted}

        handlers["ingest-congress"] = ingest_congress_handler

    if apify_client is not None:

        def ingest_apify_handler(job: Job) -> dict[str, int]:
            payload = job.payload
            for name in ("actor_id", "platform", "query", "instrument_id"):
                if name not in payload:
                    raise ValueError(f"ingest-apify-mentions payload missing {name}")
            now = clock.now()
            inserted = ingest_apify_mentions(
                store,
                apify_client,
                str(payload["actor_id"]),
                payload.get("input", {}),
                platform=str(payload["platform"]),
                query=str(payload["query"]),
                instrument_id=str(payload["instrument_id"]),
                retrieved_at=now,
                ingested_at=now,
            )
            return {"inserted": inserted}

        handlers["ingest-apify-mentions"] = ingest_apify_handler

    if apify_client is not None and knowledge is not None:

        def ingest_apify_companies_handler(job: Job) -> dict[str, int]:
            payload = job.payload
            if "actor_id" not in payload:
                raise ValueError("ingest-apify-companies payload missing actor_id")
            notes = ingest_apify_companies(
                knowledge,
                apify_client,
                str(payload["actor_id"]),
                payload.get("input", {}),
                available_at=clock.now(),
                topic_prefix=str(payload.get("topic_prefix", "crunchbase")),
            )
            return {"notes": notes}

        handlers["ingest-apify-companies"] = ingest_apify_companies_handler

    return handlers


def make_sandbox_handlers(
    *,
    bar_store: BarStore,
    knowledge: Any,
    orders: Any,
    broker: Any,
    clock: Clock,
    registry: Any | None = None,
) -> dict[str, Any]:
    """Handler for a scheduled, risk-gated sandbox run."""

    if registry is None:
        raise ValueError("sandbox handler requires an instrument registry")

    def sandbox_run_handler(job: Job) -> dict[str, Any]:
        payload = job.payload
        for name in ("instrument_id", "timeframe", "feed"):
            if name not in payload:
                raise ValueError(f"sandbox-run payload missing {name}")
        record = registry.get(str(payload["instrument_id"]))
        instrument = record.as_contract()
        if not instrument.active or not instrument.liquid:
            raise ValueError("sandbox instrument is not active and liquid")
        config = BacktestConfig(
            lookback=_positive_int(payload, "lookback", 20),
            entry_threshold=Decimal(str(payload.get("entry_threshold", "0.01"))),
            exit_threshold=Decimal(str(payload.get("exit_threshold", "-0.005"))),
            fee=Decimal(str(payload.get("fee", "1"))),
            slippage_fraction=Decimal(
                str(payload.get("slippage_fraction", "0.001"))
            ),
            lot_size=Decimal(str(payload.get("lot_size", "1"))),
            risk_fraction=Decimal(str(payload.get("risk_fraction", "0.01"))),
            stop_distance_fraction=Decimal(
                str(payload.get("stop_distance_fraction", "0.05"))
            ),
            max_position_fraction=Decimal(
                str(payload.get("max_position_fraction", "0.5"))
            ),
            initial_equity=Decimal(str(payload.get("equity", "100000"))),
        )
        as_of = (
            _parse_time(payload["as_of"], "as_of")
            if "as_of" in payload
            else clock.now()
        )
        spread = Decimal(str(payload.get("spread_bps", "5")))
        report = run_risk_gated_sandbox(
            bar_store,
            knowledge,
            orders,
            broker,
            policy=sandbox_policy(
                instrument.instrument_id,
                max_spread_bps=max(Decimal("50"), spread),
            ),
            instrument=instrument,
            timeframe=str(payload["timeframe"]),
            feed=str(payload["feed"]),
            as_of=as_of,
            config=config,
            spread_bps=spread,
            holding_hours=_positive_int(payload, "holding_hours", 120),
            actor=f"worker:{job.run_id}",
        )
        return {
            "approved": report.approved,
            "denied": report.denied,
            "fills": report.fills,
            "note_id": report.note_id,
        }

    return {"sandbox-run": sandbox_run_handler}


def make_control_handlers(oms: Any) -> dict[str, Any]:
    """Owner control jobs handled by the executor (not the API process)."""

    def kill_switch_handler(job: Job) -> dict[str, Any]:
        payload = job.payload
        action = str(payload.get("action", "")).strip()
        reason = str(payload.get("reason", "")).strip()
        if action == "engage":
            cancelled = oms.engage_kill_switch(
                reason=reason, actor=f"worker:{job.run_id}"
            )
            return {"engaged": True, "cancelled": cancelled}
        if action == "release":
            oms.release_kill_switch(
                reason=reason, actor=f"worker:{job.run_id}"
            )
            return {"engaged": False, "cancelled": 0}
        raise ValueError("action must be engage or release")

    return {"kill-switch": kill_switch_handler}


def make_decision_handlers(pipeline: Any) -> dict[str, Any]:
    """Handler for the verified proposal -> risk -> OMS path."""

    def proposal_decide_handler(job: Job) -> dict[str, Any]:
        payload = job.payload
        for name in ("proposal", "instrument", "plan", "portfolio"):
            if name not in payload:
                raise ValueError(f"proposal-decide payload missing {name}")
        instrument = Instrument.model_validate(payload["instrument"])
        proposal = proposal_from_payload(payload["proposal"])
        plan = plan_from_payload(payload["plan"], instrument=instrument)
        portfolio = _portfolio_from_payload(payload["portfolio"])
        outcome = pipeline.decide(
            proposal, plan, portfolio, actor=f"worker:{job.run_id}"
        )
        return {
            "proposal_id": outcome.proposal_id,
            "verified": outcome.verified,
            "approved": outcome.approved,
            "reasons": list(outcome.reasons),
            "intent_id": outcome.intent_id,
            "order_id": outcome.order_id,
            "order_status": outcome.order_status,
        }

    return {"proposal-decide": proposal_decide_handler}


def _portfolio_from_payload(payload: dict[str, Any]) -> PortfolioSnapshot:
    data = dict(payload)
    data["as_of"] = _parse_time(data["as_of"], "portfolio.as_of")
    data["positions"] = tuple(
        {
            **position,
            "instrument": Instrument.model_validate(position["instrument"]),
        }
        for position in data.get("positions", [])
    )
    if "order_times" in data:
        data["order_times"] = tuple(
            _parse_time(value, "portfolio.order_times")
            for value in data["order_times"]
        )
    return PortfolioSnapshot.model_validate(data)


def _positive_int(payload: dict[str, Any], name: str, default: int) -> int:
    raw = payload.get(name, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer") from None
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


def _parse_time(value: Any, name: str) -> datetime:
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError(f"payload {name} must be timezone-aware")
        return value
    if not isinstance(value, str):
        raise ValueError(f"payload {name} must be an ISO 8601 string")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        raise ValueError(f"payload {name} is not ISO 8601") from None
    if parsed.utcoffset() is None:
        raise ValueError(f"payload {name} must include a timezone")
    return parsed
