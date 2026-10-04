import os
from datetime import datetime, timezone

import psycopg

from trdr.migrations import apply_migrations
from trdr.seed_demo import seed_demo
from trdr.store import ObservationStore


def test_seed_demo_creates_reconstructable_synthetic_sources_once():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM observations")
        conn.execute("DELETE FROM source_snapshots")
        seed_demo(conn)
        seed_demo(conn)
        store = ObservationStore(conn)
        as_of = datetime(2025, 3, 2, tzinfo=timezone.utc)
        company = store.as_of("DEMO:COMPANY", as_of)
        macro = store.as_of("DEMO:MACRO", as_of)
        assert len(company) == 8
        assert len(macro) == 12
        assert company[0].period_end.isoformat() == "2024-12-31"
        assert macro[0].period_end.isoformat() == "2024-12-01"
        assert company[0].metadata["synthetic"] == "true"
        assert company[0].source_url.startswith("/api/v1/sources/")
        assert conn.execute("SELECT count(*) FROM source_snapshots").fetchone()[0] == 20
        assert store.as_of("DEMO:COMPANY", datetime(2025, 2, 28, tzinfo=timezone.utc)) == []
