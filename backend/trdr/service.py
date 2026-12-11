"""Process entrypoint: wire config, queue, worker, scheduler and reconciliation."""

from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Mapping

import psycopg

from trdr.alerts import Alerter, LogSink
from trdr.broker.alpaca import AlpacaBroker
from trdr.broker.base import BrokerAdapter
from trdr.broker.paper import PaperBroker
from trdr.clock import Clock, SystemClock
from trdr.config import RuntimeConfig, load_config
from trdr.handlers import (
    make_altdata_handlers,
    make_control_handlers,
    make_decision_handlers,
    make_market_data_handlers,
    make_operations_handlers,
    make_sandbox_handlers,
)
from trdr.sources.apify import ApifyClient
from trdr.sources.congress import CongressDisclosureSource
from trdr.sources.edgar import SecSubmissionsSource
from trdr.sources.form4 import Form4Source
from trdr.store import ObservationStore
from trdr.instruments import InstrumentRegistry
from trdr.jobs import JobQueue
from trdr.knowledge import KnowledgeStore
from trdr.lease import ExecutorLease
from trdr.marketdata import AlpacaDataClient, BarStore
from trdr.migrations import apply_migrations
from trdr.oms import OrderManager
from trdr.pipeline import DecisionPipeline
from trdr.policy import load_policy
from trdr.reconcile import Reconciler
from trdr.scheduler import Schedule, Scheduler
from trdr.worker import Worker


DEFAULT_RECONCILE_SECONDS = 300


@dataclass
class Runtime:
    config: RuntimeConfig
    conn: psycopg.Connection
    queue: JobQueue
    scheduler: Scheduler
    worker: Worker
    oms: OrderManager
    reconciler: Reconciler
    lease: ExecutorLease

    def tick(self, *, max_jobs: int = 50) -> dict[str, Any]:
        self.lease.renew()
        scheduled = self.scheduler.tick()
        processed = self.worker.run_forever(
            max_jobs=max_jobs, stop_when_idle=True
        )
        return {"scheduled": scheduled, "processed": processed}

    def startup(self) -> Any:
        """Reconcile once before serving; refuse to start on unexplained drift."""

        report = self.reconciler.reconcile(actor="startup")
        if report.drift:
            raise RuntimeError(
                f"startup reconciliation found {len(report.drift)} discrepancies"
            )
        return report

    def close(self) -> None:
        self.lease.release()
        self.conn.close()


def build_runtime(
    config: RuntimeConfig,
    *,
    clock: Clock | None = None,
    broker: BrokerAdapter | None = None,
    data_client: AlpacaDataClient | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Runtime:
    if config.stage == "live" and os.getenv("TRDR_ENABLE_LIVE") != "1":
        raise RuntimeError("live trading requires TRDR_ENABLE_LIVE=1")

    clock = clock or SystemClock()
    configured_schedules = altdata_schedules(os.environ)
    configured_sandbox = sandbox_schedule(os.environ)
    conn = psycopg.connect(config.database_dsn)
    apply_migrations(conn)

    if broker is None:
        if os.getenv("TRDR_BROKER", "paper") == "alpaca":
            broker = AlpacaBroker(
                config.alpaca_key_id,
                config.alpaca_secret_key,
                stage=config.stage,
                base_url=config.alpaca_base_url,
            )
        else:
            broker = PaperBroker(_unconfigured_paper_price)

    alerter = Alerter(LogSink(), clock)
    oms = OrderManager(conn, broker, clock)
    reconciler = Reconciler(oms, broker, alerter)
    handlers = make_operations_handlers(reconciler)
    handlers.update(make_control_handlers(oms))
    handlers.update(
        make_altdata_handlers(
            store=ObservationStore(conn),
            clock=clock,
            form4_source=(
                Form4Source(user_agent=os.environ["TRDR_SEC_USER_AGENT"])
                if os.getenv("TRDR_SEC_USER_AGENT")
                else None
            ),
            submissions_source=(
                SecSubmissionsSource(user_agent=os.environ["TRDR_SEC_USER_AGENT"])
                if os.getenv("TRDR_SEC_USER_AGENT")
                else None
            ),
            congress_source=CongressDisclosureSource.from_env(),
            apify_client=(
                ApifyClient(os.environ["APIFY_TOKEN"])
                if os.getenv("APIFY_TOKEN")
                else None
            ),
            knowledge=KnowledgeStore(conn, clock),
        )
    )
    if configured_sandbox is not None:
        sandbox_broker = PaperBroker(_unconfigured_paper_price)
        sandbox_orders = OrderManager(
            conn, sandbox_broker, clock, origin="sandbox"
        )
        handlers.update(
            make_sandbox_handlers(
                bar_store=BarStore(conn),
                knowledge=KnowledgeStore(conn, clock),
                orders=sandbox_orders,
                broker=sandbox_broker,
                clock=clock,
                registry=InstrumentRegistry(conn, clock),
            )
        )
    if data_client is not None:
        handlers.update(
            make_market_data_handlers(data_client, BarStore(conn), clock)
        )

    policy_file = os.getenv("TRDR_POLICY_FILE")
    if policy_file:
        risk_policy = load_policy(policy_file)
        if risk_policy.mode == "sim":
            decision_orders = OrderManager(
                conn,
                PaperBroker(_unconfigured_paper_price),
                clock,
                origin="sandbox",
            )
        else:
            if risk_policy.mode != config.stage:
                raise ValueError(
                    "risk policy mode does not match the runtime stage"
                )
            decision_orders = oms
        handlers.update(
            make_decision_handlers(
                DecisionPipeline(
                    ObservationStore(conn),
                    InstrumentRegistry(conn, clock),
                    decision_orders,
                    risk_policy,
                    clock,
                )
            )
        )

    queue = JobQueue(conn, clock)
    reconcile_seconds = int(
        os.getenv("TRDR_RECONCILE_SECONDS", str(DEFAULT_RECONCILE_SECONDS))
    )
    schedules = [Schedule("reconcile", reconcile_seconds)]
    for schedule in configured_schedules:
        if schedule.job_type not in handlers:
            raise RuntimeError(
                f"{schedule.job_type} is scheduled but its handler is not configured"
            )
        schedules.append(schedule)
    if configured_sandbox is not None:
        if "sandbox-run" not in handlers:
            raise RuntimeError(
                "sandbox-run is scheduled but its handler is not configured"
            )
        schedules.append(configured_sandbox)
    scheduler = Scheduler(queue, schedules, clock)
    worker = Worker(
        queue,
        handlers,
        worker_id=f"{config.stage}-{os.getpid()}",
        lease_seconds=int(os.getenv("TRDR_WORKER_LEASE_SECONDS", "60")),
        poll_seconds=float(os.getenv("TRDR_POLL_SECONDS", "1.0")),
        sleep=sleep,
    )
    lease = ExecutorLease(
        conn,
        holder=f"{config.stage}-{os.getpid()}",
        ttl_seconds=60,
        clock=clock,
    )
    try:
        lease.acquire()
    except Exception:
        conn.close()
        raise
    return Runtime(
        config=config,
        conn=conn,
        queue=queue,
        scheduler=scheduler,
        worker=worker,
        oms=oms,
        reconciler=reconciler,
        lease=lease,
    )


def serve(
    runtime: Runtime,
    *,
    max_cycles: int | None = None,
    interval: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    startup: bool = True,
) -> int:
    if max_cycles is not None and max_cycles < 1:
        raise ValueError("max_cycles must be positive")
    if interval < 0:
        raise ValueError("interval must not be negative")
    if startup:
        runtime.startup()
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        runtime.tick()
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            break
        sleep(interval)
    return cycles


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="run one tick")
    parser.add_argument("--max-cycles", type=int, default=None)
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args(argv)

    config = load_config()
    runtime = build_runtime(config)
    try:
        serve(
            runtime,
            max_cycles=1 if args.once else args.max_cycles,
            interval=args.interval,
        )
    finally:
        runtime.close()
    return 0


def altdata_schedules(
    env: Mapping[str, str] | None = None,
) -> list[Schedule]:
    """Build schedules from env; an incomplete group fails closed."""

    values = os.environ if env is None else env

    def get(name: str) -> str:
        return (values.get(name) or "").strip()

    schedules: list[Schedule] = []

    form4 = (
        get("TRDR_FORM4_URL"),
        get("TRDR_FORM4_INSTRUMENT_ID"),
        get("TRDR_FORM4_FILED_DATE"),
    )
    if any(form4):
        if not all(form4) or not get("TRDR_SEC_USER_AGENT"):
            raise ValueError(
                "form4 schedule requires URL, INSTRUMENT_ID, FILED_DATE "
                "and TRDR_SEC_USER_AGENT"
            )
        payload: dict[str, Any] = {
            "url": form4[0],
            "instrument_id": form4[1],
            "filed_date": form4[2],
        }
        if get("TRDR_FORM4_ACCESSION"):
            payload["accession"] = get("TRDR_FORM4_ACCESSION")
        schedules.append(
            Schedule(
                "ingest-form4",
                _interval(values, "TRDR_FORM4_INTERVAL_SECONDS", 86_400),
                payload,
            )
        )

    discovery_cik = get("TRDR_FORM4_DISCOVERY_CIK")
    if discovery_cik or get("TRDR_FORM4_DISCOVERY_INTERVAL_SECONDS"):
        if (
            not discovery_cik
            or not get("TRDR_FORM4_DISCOVERY_INSTRUMENT_ID")
            or not get("TRDR_SEC_USER_AGENT")
        ):
            raise ValueError(
                "form4 discovery schedule requires CIK, INSTRUMENT_ID and "
                "TRDR_SEC_USER_AGENT"
            )
        discovery_payload: dict[str, Any] = {
            "cik": discovery_cik,
            "instrument_id": get("TRDR_FORM4_DISCOVERY_INSTRUMENT_ID"),
        }
        limit_raw = get("TRDR_FORM4_DISCOVERY_LIMIT")
        if limit_raw:
            try:
                limit = int(limit_raw)
            except ValueError:
                raise ValueError(
                    "TRDR_FORM4_DISCOVERY_LIMIT must be an integer"
                ) from None
            if limit < 1:
                raise ValueError("TRDR_FORM4_DISCOVERY_LIMIT must be positive")
            discovery_payload["limit"] = limit
        schedules.append(
            Schedule(
                "ingest-form4-discovery",
                _interval(values, "TRDR_FORM4_DISCOVERY_INTERVAL_SECONDS", 3_600),
                discovery_payload,
            )
        )

    congress_instrument = get("TRDR_CONGRESS_INSTRUMENT_ID")
    if congress_instrument or get("TRDR_CONGRESS_INTERVAL_SECONDS"):
        if (
            not congress_instrument
            or not get("TRDR_CONGRESS_BASE_URL")
            or not get("TRDR_CONGRESS_API_KEY")
        ):
            raise ValueError(
                "congress schedule requires INSTRUMENT_ID, BASE_URL and API_KEY"
            )
        schedules.append(
            Schedule(
                "ingest-congress",
                _interval(values, "TRDR_CONGRESS_INTERVAL_SECONDS", 86_400),
                {
                    "instrument_id": congress_instrument,
                    "chamber": get("TRDR_CONGRESS_CHAMBER") or "house",
                },
            )
        )

    actor = get("TRDR_APIFY_ACTOR_ID")
    if actor:
        for name in (
            "TRDR_APIFY_PLATFORM",
            "TRDR_APIFY_QUERY",
            "TRDR_APIFY_INSTRUMENT_ID",
            "APIFY_TOKEN",
        ):
            if not get(name):
                raise ValueError(f"apify mentions schedule requires {name}")
        schedules.append(
            Schedule(
                "ingest-apify-mentions",
                _interval(values, "TRDR_APIFY_INTERVAL_SECONDS", 3_600),
                {
                    "actor_id": actor,
                    "platform": get("TRDR_APIFY_PLATFORM"),
                    "query": get("TRDR_APIFY_QUERY"),
                    "instrument_id": get("TRDR_APIFY_INSTRUMENT_ID"),
                    "input": _json_input(values, "TRDR_APIFY_INPUT_JSON"),
                },
            )
        )

    company_actor = get("TRDR_APIFY_COMPANIES_ACTOR_ID")
    if company_actor or get("TRDR_APIFY_COMPANIES_INTERVAL_SECONDS"):
        if not company_actor or not get("APIFY_TOKEN"):
            raise ValueError(
                "apify companies schedule requires ACTOR_ID and APIFY_TOKEN"
            )
        schedules.append(
            Schedule(
                "ingest-apify-companies",
                _interval(values, "TRDR_APIFY_COMPANIES_INTERVAL_SECONDS", 86_400),
                {
                    "actor_id": company_actor,
                    "topic_prefix": get("TRDR_APIFY_COMPANIES_TOPIC")
                    or "crunchbase",
                    "input": _json_input(values, "TRDR_APIFY_COMPANIES_INPUT_JSON"),
                },
            )
        )

    return schedules


def sandbox_schedule(
    env: Mapping[str, str] | None = None,
) -> Schedule | None:
    values = os.environ if env is None else env

    def get(name: str) -> str:
        return (values.get(name) or "").strip()

    instrument = get("TRDR_SANDBOX_INSTRUMENT_ID")
    if not instrument:
        group = [
            get(name)
            for name in (
                "TRDR_SANDBOX_SYMBOL",
                "TRDR_SANDBOX_TIMEFRAME",
                "TRDR_SANDBOX_FEED",
                "TRDR_SANDBOX_EQUITY",
                "TRDR_SANDBOX_INTERVAL_SECONDS",
            )
        ]
        if any(group):
            raise ValueError(
                "sandbox schedule requires TRDR_SANDBOX_INSTRUMENT_ID"
            )
        return None

    payload: dict[str, Any] = {
        "instrument_id": instrument,
        "symbol": get("TRDR_SANDBOX_SYMBOL") or instrument,
        "asset_class": get("TRDR_SANDBOX_ASSET_CLASS") or "equity",
        "sector": get("TRDR_SANDBOX_SECTOR") or "unknown",
        "timeframe": get("TRDR_SANDBOX_TIMEFRAME") or "1Day",
        "feed": get("TRDR_SANDBOX_FEED") or "SIP",
    }
    for env_name, payload_name in (
        ("TRDR_SANDBOX_ENTRY_THRESHOLD", "entry_threshold"),
        ("TRDR_SANDBOX_EXIT_THRESHOLD", "exit_threshold"),
        ("TRDR_SANDBOX_EQUITY", "equity"),
        ("TRDR_SANDBOX_SPREAD_BPS", "spread_bps"),
        ("TRDR_SANDBOX_FEE", "fee"),
        ("TRDR_SANDBOX_SLIPPAGE_FRACTION", "slippage_fraction"),
    ):
        value = get(env_name)
        if value:
            payload[payload_name] = value
    payload["lookback"] = _interval(values, "TRDR_SANDBOX_LOOKBACK", 20)
    payload["holding_hours"] = _interval(
        values, "TRDR_SANDBOX_HOLDING_HOURS", 120
    )
    return Schedule(
        "sandbox-run",
        _interval(values, "TRDR_SANDBOX_INTERVAL_SECONDS", 86_400),
        payload,
    )


def _interval(
    values: Mapping[str, str], name: str, default: int
) -> int:
    raw = (values.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _json_input(values: Mapping[str, str], name: str) -> dict[str, Any]:
    raw = (values.get(name) or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise ValueError(f"{name} must be valid JSON") from None
    if not isinstance(parsed, dict):
        raise ValueError(f"{name} must be a JSON object")
    return parsed


def _unconfigured_paper_price(symbol: str) -> Decimal:
    raise ValueError(
        "paper fills require an explicit price source; inject a broker"
    )


if __name__ == "__main__":
    raise SystemExit(main())
