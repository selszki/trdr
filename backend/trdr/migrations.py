"""Small, ordered PostgreSQL migrations for the single-owner store."""

from psycopg import Connection


# Stable session-level advisory lock so two processes starting at once cannot
# apply the same migration twice.
MIGRATION_LOCK_KEY = int.from_bytes(b"trdr", "big")


MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        1,
        (
            "CREATE EXTENSION IF NOT EXISTS vector",
            """CREATE TABLE source_snapshots (
                id BIGSERIAL PRIMARY KEY,
                provider TEXT NOT NULL,
                source_id TEXT NOT NULL,
                source_url TEXT NOT NULL,
                payload_hash CHAR(64) NOT NULL,
                payload JSONB NOT NULL,
                retrieved_at TIMESTAMPTZ NOT NULL,
                UNIQUE (provider, source_id, payload_hash)
            )""",
            """CREATE TABLE observations (
                id BIGSERIAL PRIMARY KEY,
                instrument_id TEXT NOT NULL,
                metric TEXT NOT NULL,
                value NUMERIC NOT NULL,
                unit TEXT NOT NULL,
                period_end DATE NOT NULL,
                published_at TIMESTAMPTZ,
                available_at TIMESTAMPTZ NOT NULL,
                ingested_at TIMESTAMPTZ NOT NULL,
                source_url TEXT NOT NULL,
                label TEXT NOT NULL CHECK (label IN ('fact', 'estimate', 'hypothesis')),
                provider TEXT NOT NULL,
                source_id TEXT NOT NULL,
                payload_hash CHAR(64) NOT NULL,
                metadata JSONB NOT NULL,
                snapshot_id BIGINT NOT NULL REFERENCES source_snapshots(id),
                UNIQUE (instrument_id, metric, period_end, unit, source_id, payload_hash)
            )""",
            "CREATE INDEX observations_as_of_idx ON observations (instrument_id, available_at, ingested_at)",
        ),
    ),
    (
        2,
        (
            "ALTER TABLE observations ADD COLUMN schema_version SMALLINT NOT NULL DEFAULT 1 CHECK (schema_version = 1)",
        ),
    ),
    (
        3,
        (
            # A job records its run id and a hash of its inputs, so a claimed run
            # is reproducible from the row alone.
            """CREATE TABLE jobs (
                id BIGSERIAL PRIMARY KEY,
                run_id TEXT NOT NULL,
                job_type TEXT NOT NULL,
                input_hash CHAR(64) NOT NULL,
                payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')),
                priority INTEGER NOT NULL DEFAULT 0,
                idempotency_key TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
                worker_id TEXT,
                lease_expires_at TIMESTAMPTZ,
                run_after TIMESTAMPTZ NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                started_at TIMESTAMPTZ,
                finished_at TIMESTAMPTZ,
                result JSONB,
                error TEXT
            )""",
            """CREATE UNIQUE INDEX jobs_idempotency_key_idx ON jobs (idempotency_key)
                WHERE idempotency_key IS NOT NULL""",
            "CREATE INDEX jobs_claim_idx ON jobs (status, run_after, priority DESC, id)",
            "CREATE INDEX jobs_run_id_idx ON jobs (run_id)",
            # Capability flags default to false: an instrument is not tradable,
            # liquid or shortable until the registry says so (fail closed).
            """CREATE TABLE instruments (
                instrument_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                asset_class TEXT NOT NULL CHECK (asset_class IN ('equity', 'etf', 'crypto')),
                sector TEXT NOT NULL DEFAULT 'unknown',
                exchange TEXT,
                cik TEXT,
                active BOOLEAN NOT NULL DEFAULT FALSE,
                liquid BOOLEAN NOT NULL DEFAULT FALSE,
                leveraged BOOLEAN NOT NULL DEFAULT FALSE,
                marginable BOOLEAN NOT NULL DEFAULT FALSE,
                shortable BOOLEAN NOT NULL DEFAULT FALSE,
                borrow_rate NUMERIC,
                lot_size NUMERIC NOT NULL DEFAULT 1 CHECK (lot_size > 0),
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )""",
            # An alias is unique per start date, so a symbol can move to a
            # different instrument over time (renames, re-listings).
            """CREATE TABLE instrument_aliases (
                id BIGSERIAL PRIMARY KEY,
                alias TEXT NOT NULL,
                instrument_id TEXT NOT NULL REFERENCES instruments(instrument_id),
                valid_from DATE NOT NULL,
                valid_to DATE,
                CHECK (valid_to IS NULL OR valid_to > valid_from)
            )""",
            """CREATE UNIQUE INDEX instrument_aliases_unique_idx
                ON instrument_aliases (alias, valid_from)""",
            "CREATE INDEX instrument_aliases_lookup_idx ON instrument_aliases (alias)",
            """CREATE TABLE audit_log (
                id BIGSERIAL PRIMARY KEY,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                subject TEXT,
                detail JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL
            )""",
            "CREATE INDEX audit_log_created_idx ON audit_log (created_at)",
        ),
    ),
    (
        4,
        (
            # A bar is identified by its instrument, feed and market time plus a
            # payload hash, so a corrected print is kept as a new revision
            # rather than overwriting history.
            """CREATE TABLE bars (
                id BIGSERIAL PRIMARY KEY,
                instrument_id TEXT NOT NULL REFERENCES instruments(instrument_id),
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                feed TEXT NOT NULL,
                market_at TIMESTAMPTZ NOT NULL,
                open NUMERIC NOT NULL,
                high NUMERIC NOT NULL,
                low NUMERIC NOT NULL,
                close NUMERIC NOT NULL,
                volume NUMERIC NOT NULL CHECK (volume >= 0),
                trade_count BIGINT CHECK (trade_count IS NULL OR trade_count >= 0),
                vwap NUMERIC,
                ingested_at TIMESTAMPTZ NOT NULL,
                payload_hash CHAR(64) NOT NULL,
                UNIQUE (instrument_id, timeframe, feed, market_at, payload_hash)
            )""",
            """CREATE INDEX bars_as_of_idx
                ON bars (instrument_id, timeframe, feed, market_at, ingested_at DESC)""",
        ),
    ),
    (
        5,
        (
            """CREATE TABLE orders (
                order_id TEXT PRIMARY KEY,
                client_order_id TEXT NOT NULL UNIQUE,
                intent_id TEXT NOT NULL,
                risk_decision_id TEXT NOT NULL,
                instrument_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
                quantity NUMERIC NOT NULL CHECK (quantity > 0),
                order_type TEXT NOT NULL,
                time_in_force TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN (
                    'proposed', 'submitted', 'acknowledged', 'partially_filled',
                    'filled', 'cancelled', 'rejected', 'expired', 'unknown')),
                broker_order_id TEXT,
                filled_quantity NUMERIC NOT NULL DEFAULT 0 CHECK (filled_quantity >= 0),
                average_price NUMERIC,
                created_at TIMESTAMPTZ NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL,
                CHECK (filled_quantity <= quantity)
            )""",
            "CREATE INDEX orders_open_idx ON orders (status, updated_at)",
            "CREATE INDEX orders_broker_id_idx ON orders (broker_order_id)",
            """CREATE TABLE order_events (
                id BIGSERIAL PRIMARY KEY,
                event_id TEXT NOT NULL UNIQUE,
                order_id TEXT NOT NULL REFERENCES orders(order_id),
                event_type TEXT NOT NULL CHECK (event_type IN (
                    'proposed', 'approved', 'denied', 'submitted', 'acknowledged',
                    'partially_filled', 'filled', 'cancelled', 'rejected', 'expired',
                    'unknown')),
                occurred_at TIMESTAMPTZ NOT NULL,
                detail TEXT NOT NULL,
                raw_payload_hash CHAR(64),
                risk_decision_id TEXT
            )""",
            "CREATE INDEX order_events_order_idx ON order_events (order_id, id)",
            """CREATE TABLE fills (
                fill_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL REFERENCES orders(order_id),
                instrument_id TEXT NOT NULL,
                side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
                quantity NUMERIC NOT NULL CHECK (quantity > 0),
                price NUMERIC NOT NULL CHECK (price > 0),
                fee NUMERIC NOT NULL DEFAULT 0 CHECK (fee >= 0),
                slippage NUMERIC NOT NULL DEFAULT 0 CHECK (slippage >= 0),
                filled_at TIMESTAMPTZ NOT NULL
            )""",
            "CREATE INDEX fills_order_idx ON fills (order_id)",
            """CREATE TABLE kill_switch_state (
                id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
                engaged BOOLEAN NOT NULL DEFAULT FALSE,
                reason TEXT,
                actor TEXT,
                updated_at TIMESTAMPTZ NOT NULL
            )""",
            "INSERT INTO kill_switch_state (id, engaged, updated_at) VALUES (1, FALSE, now())",
        ),
    ),
    (
        6,
        (
            """CREATE TABLE incidents (
                incident_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                severity TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
                detail JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL,
                resolved_at TIMESTAMPTZ
            )""",
            """CREATE INDEX incidents_open_idx ON incidents (created_at)
                WHERE resolved_at IS NULL""",
        ),
    ),
    (
        7,
        (
            """CREATE TABLE hypotheses (
                hypothesis_id TEXT PRIMARY KEY,
                statement TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'testing', 'supported', 'rejected', 'abandoned')),
                created_at TIMESTAMPTZ NOT NULL
            )""",
            """CREATE TABLE experiments (
                experiment_id TEXT PRIMARY KEY,
                hypothesis_id TEXT NOT NULL REFERENCES hypotheses(hypothesis_id),
                status TEXT NOT NULL DEFAULT 'proposed'
                    CHECK (status IN ('proposed', 'running', 'succeeded', 'failed', 'rejected')),
                code_hash CHAR(64),
                parameter_hash CHAR(64),
                prompt_hash CHAR(64),
                data_slice JSONB NOT NULL DEFAULT '{}'::jsonb,
                cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
                created_at TIMESTAMPTZ NOT NULL,
                finished_at TIMESTAMPTZ
            )""",
            """CREATE TABLE experiment_results (
                id BIGSERIAL PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                metric TEXT NOT NULL,
                value NUMERIC NOT NULL,
                sample_size INTEGER CHECK (sample_size IS NULL OR sample_size >= 0),
                verdict TEXT,
                created_at TIMESTAMPTZ NOT NULL
            )""",
            """CREATE TABLE knowledge_notes (
                note_id TEXT PRIMARY KEY,
                instrument_id TEXT,
                topic TEXT NOT NULL,
                body TEXT NOT NULL,
                label TEXT NOT NULL CHECK (label IN ('fact', 'estimate', 'hypothesis')),
                evidence_ids TEXT[] NOT NULL DEFAULT '{}',
                model_id TEXT,
                prompt_version TEXT,
                embedding vector,
                payload_hash CHAR(64) NOT NULL,
                superseded_by TEXT,
                available_at TIMESTAMPTZ NOT NULL,
                created_at TIMESTAMPTZ NOT NULL
            )""",
            """CREATE INDEX knowledge_notes_as_of_idx
                ON knowledge_notes (instrument_id, available_at)""",
            """CREATE TABLE signal_calibration (
                signal_id TEXT NOT NULL,
                model_id TEXT,
                prompt_version TEXT,
                horizon TEXT NOT NULL,
                sample_size INTEGER NOT NULL CHECK (sample_size >= 0),
                brier_score NUMERIC,
                hit_rate NUMERIC,
                updated_at TIMESTAMPTZ NOT NULL,
                PRIMARY KEY (signal_id, model_id, prompt_version, horizon)
            )""",
        ),
    ),
    (
        8,
        (
            "ALTER TABLE orders ADD COLUMN sleeve TEXT NOT NULL DEFAULT 'unknown'",
            "ALTER TABLE orders ADD COLUMN horizon TEXT NOT NULL DEFAULT 'position'",
            "ALTER TABLE orders DROP CONSTRAINT IF EXISTS orders_side_check",
            """ALTER TABLE orders ADD CONSTRAINT orders_side_check
                CHECK (side IN ('buy', 'sell', 'short', 'cover'))""",
            "ALTER TABLE fills DROP CONSTRAINT IF EXISTS fills_side_check",
            """ALTER TABLE fills ADD CONSTRAINT fills_side_check
                CHECK (side IN ('buy', 'sell', 'short', 'cover'))""",
        ),
    ),
    (
        9,
        (
            "ALTER TABLE orders ADD COLUMN origin TEXT NOT NULL DEFAULT 'live'",
            "ALTER TABLE fills ADD COLUMN origin TEXT NOT NULL DEFAULT 'live'",
            "CREATE INDEX orders_origin_idx ON orders (origin, status)",
        ),
    ),
    (
        10,
        (
            """CREATE TABLE executor_lease (
                id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
                holder TEXT,
                expires_at TIMESTAMPTZ,
                updated_at TIMESTAMPTZ NOT NULL
            )""",
            "INSERT INTO executor_lease (id, updated_at) VALUES (1, now())",
        ),
    ),
    (
        11,
        (
            """CREATE TABLE trade_intents (
                intent_id TEXT PRIMARY KEY,
                schema_version SMALLINT NOT NULL,
                intent JSONB NOT NULL,
                digest CHAR(64) NOT NULL,
                created_at TIMESTAMPTZ NOT NULL
            )""",
            """CREATE TABLE risk_decisions (
                decision_id TEXT PRIMARY KEY,
                intent_id TEXT NOT NULL,
                approved BOOLEAN NOT NULL,
                reasons TEXT[] NOT NULL DEFAULT '{}',
                mode TEXT NOT NULL,
                decision JSONB NOT NULL,
                digest CHAR(64) NOT NULL,
                evaluated_at TIMESTAMPTZ NOT NULL
            )""",
            """CREATE INDEX risk_decisions_intent_idx
                ON risk_decisions (intent_id, evaluated_at DESC)""",
            """CREATE TABLE portfolio_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                as_of TIMESTAMPTZ NOT NULL,
                equity NUMERIC NOT NULL,
                cash NUMERIC NOT NULL,
                snapshot JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL
            )""",
            """CREATE TABLE positions (
                snapshot_id TEXT NOT NULL REFERENCES portfolio_snapshots(snapshot_id),
                instrument_id TEXT NOT NULL,
                quantity NUMERIC NOT NULL,
                market_price NUMERIC NOT NULL,
                cost_basis NUMERIC NOT NULL,
                side TEXT NOT NULL DEFAULT 'long',
                PRIMARY KEY (snapshot_id, instrument_id)
            )""",
        ),
    ),
)


def apply_migrations(conn: Connection) -> None:
    conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )"""
        )
        applied = {
            row[0] for row in conn.execute("SELECT version FROM schema_migrations")
        }
        for version, statements in MIGRATIONS:
            if version in applied:
                continue
            for statement in statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s)", (version,)
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
        conn.commit()
