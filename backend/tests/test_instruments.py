import os
from datetime import date, datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from trdr.clock import FixedClock
from trdr.instruments import InstrumentRegistry
from trdr.migrations import apply_migrations


UTC = timezone.utc
START = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)


@pytest.fixture
def registry():
    dsn = os.environ["TRDR_TEST_DSN"]
    assert "trdr_test" in dsn, "integration tests require the dedicated trdr_test database"
    with psycopg.connect(dsn) as conn:
        apply_migrations(conn)
        conn.execute("DELETE FROM bars")
        conn.execute("DELETE FROM instrument_aliases")
        conn.execute("DELETE FROM instruments")
        conn.execute("DELETE FROM audit_log")
        conn.commit()
        yield InstrumentRegistry(conn, FixedClock(START))


def test_new_instrument_fails_closed_until_flags_are_set(registry):
    record = registry.add("AAPL", "AAPL", "equity", sector="technology")
    assert record.active is False
    assert record.liquid is False
    assert record.shortable is False
    assert record.borrow_rate is None
    assert record.lot_size == Decimal("1")
    assert registry.resolve("AAPL") == record
    assert registry.resolve("AAPL", date(2025, 1, 1)) is None
    assert registry.resolve("UNKNOWN") is None


def test_duplicate_instrument_is_rejected(registry):
    registry.add("AAPL", "AAPL", "equity", sector="technology")
    with pytest.raises(ValueError, match="already registered"):
        registry.add("AAPL", "AAPL", "equity", sector="technology")


def test_aliases_resolve_to_the_instrument_that_held_the_symbol(registry):
    first = registry.add("OLD", "XYZ", "equity", sector="technology", alias_from=date(2024, 1, 1))
    second = registry.add("NEW", "XYZ", "equity", sector="technology", alias_from=date(2025, 1, 1))
    registry.end_alias("XYZ", "OLD", valid_to=date(2025, 1, 1))
    assert registry.resolve("XYZ", date(2024, 6, 1)) == first
    assert registry.resolve("XYZ", date(2025, 6, 1)) == second


def test_overlapping_aliases_are_ambiguous(registry):
    registry.add("A", "XYZ", "equity", sector="technology", alias_from=date(2024, 1, 1))
    registry.add_alias("XYZ", "A", valid_from=date(2024, 6, 1))
    with pytest.raises(ValueError, match="ambiguous"):
        registry.resolve("XYZ", date(2024, 7, 1))


def test_alias_start_date_is_unique(registry):
    registry.add("A", "XYZ", "equity", sector="technology", alias_from=date(2024, 1, 1))
    with pytest.raises(ValueError, match="already assigned"):
        registry.add_alias("XYZ", "A", valid_from=date(2024, 1, 1))
    registry.conn.rollback()


def test_capabilities_can_be_raised_and_are_audited(registry):
    registry.add("AAPL", "AAPL", "equity", sector="technology")
    updated = registry.set_capabilities(
        "AAPL", active=True, liquid=True, shortable=True, actor="owner"
    )
    assert updated.active and updated.liquid and updated.shortable
    actions = [
        row[0]
        for row in registry.conn.execute(
            "SELECT action FROM audit_log ORDER BY id"
        ).fetchall()
    ]
    assert "instrument.added" in actions
    assert "instrument.updated" in actions


def test_record_maps_to_the_decision_contract(registry):
    record = registry.add(
        "AAPL", "AAPL", "equity", sector="technology", active=True, liquid=True,
        borrow_rate="0.03", lot_size="1",
    )
    contract = record.as_contract()
    assert contract.instrument_id == "AAPL"
    assert contract.asset_class == "equity"
    assert contract.active and contract.liquid


def test_invalid_registry_inputs_fail_closed(registry):
    with pytest.raises(ValueError, match="asset_class"):
        registry.add("X", "X", "option")
    with pytest.raises(ValueError, match="lot_size"):
        registry.add("X", "X", "equity", lot_size="0")
    with pytest.raises(ValueError, match="borrow_rate"):
        registry.add("X", "X", "equity", borrow_rate="-0.01")
    with pytest.raises(KeyError):
        registry.get("MISSING")
