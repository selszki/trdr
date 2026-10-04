"""Small, ordered PostgreSQL migrations for the single-owner M1 store."""

from psycopg import Connection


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
)


def apply_migrations(conn: Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )"""
    )
    applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    for version, statements in MIGRATIONS:
        if version in applied:
            continue
        for statement in statements:
            conn.execute(statement)
        conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
    conn.commit()
