"""Process entrypoint: wire config, queue, worker, scheduler and reconciliation."""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

import psycopg

from trdr.alerts import Alerter, LogSink
from trdr.broker.alpaca import AlpacaBroker
from trdr.broker.base import BrokerAdapter
from trdr.broker.paper import PaperBroker
from trdr.clock import Clock, SystemClock
from trdr.config import RuntimeConfig, load_config
from trdr.handlers import (
    make_altdata_handlers,
    make_market_data_handlers,
    make_operations_handlers,
)
from trdr.sources.apify import ApifyClient
from trdr.sources.congress import CongressDisclosureSource
from trdr.sources.form4 import Form4Source
from trdr.store import ObservationStore
from trdr.jobs import JobQueue
from trdr.marketdata import AlpacaDataClient, BarStore
from trdr.migrations import apply_migrations
from trdr.oms import OrderManager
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

    def tick(self, *, max_jobs: int = 50) -> dict[str, Any]:
        scheduled = self.scheduler.tick()
        processed = self.worker.run_forever(
            max_jobs=max_jobs, stop_when_idle=True
        )
        return {"scheduled": scheduled, "processed": processed}

    def close(self) -> None:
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
    handlers.update(
        make_altdata_handlers(
            store=ObservationStore(conn),
            clock=clock,
            form4_source=(
                Form4Source(user_agent=os.environ["TRDR_SEC_USER_AGENT"])
                if os.getenv("TRDR_SEC_USER_AGENT")
                else None
            ),
            congress_source=CongressDisclosureSource.from_env(),
            apify_client=(
                ApifyClient(os.environ["APIFY_TOKEN"])
                if os.getenv("APIFY_TOKEN")
                else None
            ),
        )
    )
    if data_client is not None:
        handlers.update(
            make_market_data_handlers(data_client, BarStore(conn), clock)
        )

    queue = JobQueue(conn, clock)
    reconcile_seconds = int(
        os.getenv("TRDR_RECONCILE_SECONDS", str(DEFAULT_RECONCILE_SECONDS))
    )
    scheduler = Scheduler(
        queue, [Schedule("reconcile", reconcile_seconds)], clock
    )
    worker = Worker(
        queue,
        handlers,
        worker_id=f"{config.stage}-{os.getpid()}",
        lease_seconds=int(os.getenv("TRDR_WORKER_LEASE_SECONDS", "60")),
        poll_seconds=float(os.getenv("TRDR_POLL_SECONDS", "1.0")),
        sleep=sleep,
    )
    return Runtime(
        config=config,
        conn=conn,
        queue=queue,
        scheduler=scheduler,
        worker=worker,
        oms=oms,
        reconciler=reconciler,
    )


def serve(
    runtime: Runtime,
    *,
    max_cycles: int | None = None,
    interval: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    if max_cycles is not None and max_cycles < 1:
        raise ValueError("max_cycles must be positive")
    if interval < 0:
        raise ValueError("interval must not be negative")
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


def _unconfigured_paper_price(symbol: str) -> Decimal:
    raise ValueError(
        "paper fills require an explicit price source; inject a broker"
    )


if __name__ == "__main__":
    raise SystemExit(main())
