from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from trdr.decisions import Instrument
from trdr.planner import EntryPlan, PlanRejected, plan_entry, plan_from_payload
from trdr.verify import Claim, EvidenceRecord, Proposal, VerificationMesh


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)
INSTRUMENT = Instrument(
    instrument_id="AAPL",
    symbol="AAPL",
    asset_class="equity",
    sector="technology",
    active=True,
    liquid=True,
)


def proposal(**overrides):
    values = dict(
        proposal_id="p1",
        instrument_id="AAPL",
        thesis="Revenue growth and expanding margins support a long thesis.",
        opposing_case="Demand could slow and margins could compress next year.",
        invalidation="Exit if revenue growth falls below five percent.",
        alternatives=("hold cash",),
        claims=(Claim("Revenue is 100", "e1", Decimal("100"), Decimal("0.5")),),
        statistical_support=True,
        confidence=Decimal("0.8"),
    )
    values.update(overrides)
    return Proposal(**values)


def report_for(proposal):
    evidence = {
        "e1": EvidenceRecord(
            evidence_id="e1",
            value=Decimal("100"),
            available_at=NOW - timedelta(hours=1),
            source_url="https://example.test/source",
        )
    }
    return VerificationMesh(
        evidence=evidence.get,
        entity=lambda instrument_id: instrument_id == "AAPL",
        decision_at=NOW,
    ).verify(proposal)


def plan(**overrides):
    values = dict(
        instrument=INSTRUMENT,
        as_of=NOW,
        market_data_at=NOW - timedelta(minutes=15),
        reference_price=Decimal("100"),
        equity=Decimal("100000"),
        daily_volume=Decimal("1000000"),
        spread_bps=Decimal("5"),
        risk_fraction=Decimal("0.01"),
        stop_distance_fraction=Decimal("0.1"),
        max_position_fraction=Decimal("0.5"),
    )
    values.update(overrides)
    return EntryPlan(**values)


def test_verified_proposal_becomes_a_sized_swing_intent():
    proposal_value = proposal()
    intent = plan_entry(proposal_value, report_for(proposal_value), plan(horizon="swing"))
    assert intent.sleeve == "tactical"
    assert intent.horizon == "swing"
    assert intent.quantity == Decimal("100")
    assert intent.holding_period_hours == 120
    assert intent.evidence_ids == ("e1",)
    assert intent.mode == "paper"


def test_position_horizon_maps_to_the_fundamental_sleeve():
    proposal_value = proposal()
    intent = plan_entry(
        proposal_value, report_for(proposal_value), plan(horizon="position")
    )
    assert intent.sleeve == "fundamental"
    assert intent.holding_period_hours == 8760


def test_sizing_caps_the_quantity():
    proposal_value = proposal()
    intent = plan_entry(
        proposal_value,
        report_for(proposal_value),
        plan(risk_fraction=Decimal("0.5"), max_position_fraction=Decimal("0.1")),
    )
    assert intent.quantity == Decimal("100")


def test_a_rejected_verification_cannot_produce_an_intent():
    proposal_value = proposal(statistical_support=False)
    report = report_for(proposal_value)
    assert report.approved is False
    with pytest.raises(PlanRejected, match="verification failed"):
        plan_entry(proposal_value, report, plan())


def test_report_must_match_the_proposal():
    proposal_value = proposal()
    other = proposal(proposal_id="p2")
    with pytest.raises(PlanRejected, match="does not match"):
        plan_entry(other, report_for(proposal_value), plan())


def test_ineligible_instrument_and_unknown_horizon_are_rejected():
    proposal_value = proposal()
    report = report_for(proposal_value)
    ineligible = INSTRUMENT.model_copy(update={"leveraged": True})
    with pytest.raises(PlanRejected, match="not eligible"):
        plan_entry(proposal_value, report, plan(instrument=ineligible))
    with pytest.raises(PlanRejected, match="unknown horizon"):
        plan_entry(proposal_value, report, plan(horizon="scalp"))


def test_zero_quantity_is_rejected():
    proposal_value = proposal()
    with pytest.raises(PlanRejected, match="no quantity"):
        plan_entry(
            proposal_value,
            report_for(proposal_value),
            plan(reference_price=Decimal("1000000")),
        )


def test_plan_from_payload_parses_jsonish_values():
    payload = {
        "as_of": NOW.isoformat(),
        "market_data_at": (NOW - timedelta(minutes=15)).isoformat(),
        "reference_price": "100",
        "equity": "100000",
        "daily_volume": "1000000",
        "spread_bps": "5",
        "risk_fraction": "0.01",
        "stop_distance_fraction": "0.05",
        "max_position_fraction": "0.5",
    }
    plan = plan_from_payload(payload, instrument=INSTRUMENT)
    assert plan.reference_price == Decimal("100")
    assert plan.as_of == NOW
    assert plan.market_data_at == NOW - timedelta(minutes=15)
    assert plan.time_in_force == "day"
    assert (
        plan_from_payload(
            payload | {"time_in_force": "gtc"}, instrument=INSTRUMENT
        ).time_in_force
        == "gtc"
    )

    with pytest.raises(ValueError, match="missing"):
        plan_from_payload({}, instrument=INSTRUMENT)
    with pytest.raises(ValueError, match="timezone"):
        plan_from_payload(
            payload | {"as_of": "2026-01-05T15:00:00"}, instrument=INSTRUMENT
        )


def test_short_entry_requires_shortable_and_marginable_instrument():
    proposal_value = proposal()
    verdict = report_for(proposal_value)
    with pytest.raises(PlanRejected, match="shortable"):
        plan_entry(proposal_value, verdict, plan(side="short"))

    instrument = INSTRUMENT.model_copy(update={"shortable": True, "marginable": True})
    intent = plan_entry(
        proposal_value, verdict, plan(side="short", instrument=instrument)
    )
    assert intent.side == "short"
    assert intent.leverage == Decimal("1")


def test_side_and_leverage_are_validated():
    proposal_value = proposal()
    verdict = report_for(proposal_value)
    with pytest.raises(PlanRejected, match="buy or short"):
        plan_entry(proposal_value, verdict, plan(side="cover"))
    with pytest.raises(PlanRejected, match="leverage"):
        plan_entry(proposal_value, verdict, plan(leverage=Decimal("5")))
