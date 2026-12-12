from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from trdr.verify import Claim, EvidenceRecord, Proposal, VerificationMesh


UTC = timezone.utc
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=UTC)


def evidence(**records):
    return {
        key: EvidenceRecord(
            evidence_id=key,
            value=value,
            available_at=NOW - timedelta(hours=1),
            source_url="https://example.test/source",
        )
        for key, value in records.items()
    }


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


def mesh(records, **overrides):
    return VerificationMesh(
        evidence=records.get,
        entity=lambda instrument_id: instrument_id in {"AAPL", "MSFT"},
        decision_at=NOW,
        **overrides,
    )


def test_a_fully_grounded_proposal_passes_every_gate():
    report = mesh(evidence(e1=Decimal("100"))).verify(proposal())
    assert report.approved is True
    assert report.reasons == ()
    assert [gate.gate for gate in report.gates] == [
        "schema",
        "entity",
        "grounding",
        "time_travel",
        "contradiction",
        "adversarial",
        "statistical",
        "confidence",
    ]


def test_unsupported_or_wrong_numbers_fail_grounding():
    report = mesh(evidence(e1=Decimal("90"))).verify(proposal())
    assert report.approved is False
    assert any(reason.startswith("grounding:") for reason in report.reasons)

    missing = mesh({}).verify(proposal())
    assert any("no evidence" in reason for reason in missing.reasons)


def test_grounding_can_recompute_from_the_payload():
    records = evidence(e1=Decimal("100"))
    good = VerificationMesh(
        evidence=records.get,
        entity=lambda instrument_id: instrument_id == "AAPL",
        decision_at=NOW,
        recompute=lambda record: Decimal("100"),
    )
    assert good.verify(proposal()).approved is True

    bad = VerificationMesh(
        evidence=records.get,
        entity=lambda instrument_id: instrument_id == "AAPL",
        decision_at=NOW,
        recompute=lambda record: Decimal("90"),
    )
    report = bad.verify(proposal())
    assert any(reason.startswith("grounding:") for reason in report.reasons)

    missing = VerificationMesh(
        evidence=records.get,
        entity=lambda instrument_id: instrument_id == "AAPL",
        decision_at=NOW,
        recompute=lambda record: None,
    )
    report = missing.verify(proposal())
    assert any("cannot be recomputed" in reason for reason in report.reasons)


def test_future_evidence_fails_time_travel():
    records = evidence(e1=Decimal("100"))
    records["e1"] = EvidenceRecord(
        evidence_id="e1",
        value=Decimal("100"),
        available_at=NOW + timedelta(seconds=1),
        source_url="https://example.test/source",
    )
    report = mesh(records).verify(proposal())
    assert any(reason.startswith("time_travel:") for reason in report.reasons)


def test_unknown_entity_fails_closed():
    report = mesh(evidence(e1=Decimal("100"))).verify(proposal(instrument_id="UNKNOWN"))
    assert any(reason.startswith("entity:") for reason in report.reasons)


def test_conflicting_values_for_the_same_evidence_fail():
    claims = (
        Claim("Revenue is 100", "e1", Decimal("100")),
        Claim("Revenue is 120", "e1", Decimal("120")),
    )
    report = mesh(evidence(e1=Decimal("100"))).verify(proposal(claims=claims))
    assert any(reason.startswith("contradiction:") for reason in report.reasons)


def test_weak_opposing_case_or_missing_alternatives_fail():
    report = mesh(evidence(e1=Decimal("100"))).verify(
        proposal(opposing_case="no", invalidation="no")
    )
    assert any(reason.startswith("adversarial:") for reason in report.reasons)

    report = mesh(evidence(e1=Decimal("100"))).verify(proposal(alternatives=()))
    assert any(reason.startswith("schema:") for reason in report.reasons)


def test_missing_statistical_support_fails_when_required():
    report = mesh(evidence(e1=Decimal("100"))).verify(
        proposal(statistical_support=False)
    )
    assert any(reason.startswith("statistical:") for reason in report.reasons)

    not_required = mesh(
        evidence(e1=Decimal("100")), statistical_required=False
    ).verify(proposal(statistical_support=False))
    assert not_required.approved is True


def test_confidence_threshold_is_enforced():
    report = mesh(evidence(e1=Decimal("100")), min_confidence=Decimal("0.9")).verify(
        proposal(confidence=Decimal("0.5"))
    )
    assert any(reason.startswith("confidence:") for reason in report.reasons)

    invalid = mesh(evidence(e1=Decimal("100"))).verify(proposal(confidence="abc"))
    assert any(reason.startswith("confidence:") for reason in invalid.reasons)


def test_mesh_rejects_a_naive_decision_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        VerificationMesh(
            evidence=evidence(e1=Decimal("100")).get,
            entity=lambda instrument_id: True,
            decision_at=datetime(2026, 1, 5, 15, 0),
        )
