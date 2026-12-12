"""Deterministic verification mesh for research-derived proposals.

The mesh is the boundary between a model's proposal and an executable intent.
Every gate is deterministic; a model can never approve itself, and any missing
evidence, future information, contradiction or unsupported claim fails closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Callable


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_id: str
    value: Decimal | None
    available_at: datetime
    source_url: str


@dataclass(frozen=True)
class Claim:
    text: str
    evidence_id: str
    value: Decimal | None = None
    tolerance: Decimal = Decimal("0")


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    instrument_id: str
    thesis: str
    opposing_case: str
    invalidation: str
    alternatives: tuple[str, ...]
    claims: tuple[Claim, ...]
    statistical_support: bool = False
    confidence: Decimal = Decimal("0")


@dataclass(frozen=True)
class GateResult:
    gate: str
    passed: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class VerificationReport:
    proposal_id: str
    approved: bool
    gates: tuple[GateResult, ...]
    reasons: tuple[str, ...]


class VerificationMesh:
    def __init__(
        self,
        *,
        evidence: Callable[[str], EvidenceRecord | None],
        entity: Callable[[str], bool],
        decision_at: datetime,
        min_confidence: Decimal = Decimal("0.5"),
        statistical_required: bool = True,
        recompute: Callable[[EvidenceRecord], Decimal | None] | None = None,
    ):
        if not isinstance(decision_at, datetime) or decision_at.utcoffset() is None:
            raise ValueError("decision_at must be timezone-aware")
        if not Decimal("0") <= min_confidence <= Decimal("1"):
            raise ValueError("min_confidence must be in [0, 1]")
        self.evidence = evidence
        self.entity = entity
        self.decision_at = decision_at
        self.min_confidence = min_confidence
        self.statistical_required = statistical_required
        self.recompute = recompute

    def verify(self, proposal: Proposal) -> VerificationReport:
        gates = (
            self._schema(proposal),
            self._entity(proposal),
            self._grounding(proposal),
            self._time_travel(proposal),
            self._contradiction(proposal),
            self._adversarial(proposal),
            self._statistical(proposal),
            self._confidence(proposal),
        )
        approved = all(gate.passed for gate in gates)
        reasons = tuple(
            f"{gate.gate}:{reason}" for gate in gates for reason in gate.reasons
        )
        return VerificationReport(
            proposal_id=proposal.proposal_id,
            approved=approved,
            gates=gates,
            reasons=reasons,
        )

    def _schema(self, proposal: Proposal) -> GateResult:
        missing = [
            name
            for name in ("proposal_id", "instrument_id", "thesis", "opposing_case", "invalidation")
            if not str(getattr(proposal, name)).strip()
        ]
        if not proposal.alternatives:
            missing.append("alternatives")
        if not proposal.claims:
            missing.append("claims")
        return GateResult("schema", not missing, tuple(f"missing {name}" for name in missing))

    def _entity(self, proposal: Proposal) -> GateResult:
        try:
            known = bool(self.entity(proposal.instrument_id))
        except Exception:
            known = False
        return GateResult("entity", known, () if known else ("unknown instrument",))

    def _grounding(self, proposal: Proposal) -> GateResult:
        reasons: list[str] = []
        for claim in proposal.claims:
            record = self.evidence(claim.evidence_id)
            if record is None:
                reasons.append(f"no evidence for {claim.evidence_id}")
                continue
            if claim.value is None:
                continue
            recomputed = (
                self.recompute(record)
                if self.recompute is not None
                else record.value
            )
            if recomputed is None:
                reasons.append(
                    f"evidence {claim.evidence_id} cannot be recomputed"
                )
                continue
            difference = abs(claim.value - recomputed)
            if difference > claim.tolerance:
                reasons.append(
                    f"claim {claim.evidence_id} differs by {difference}"
                )
        return GateResult("grounding", not reasons, tuple(reasons))

    def _time_travel(self, proposal: Proposal) -> GateResult:
        reasons: list[str] = []
        for claim in proposal.claims:
            record = self.evidence(claim.evidence_id)
            if record is None:
                continue
            available = record.available_at
            if not isinstance(available, datetime) or available.utcoffset() is None:
                reasons.append(f"evidence {claim.evidence_id} has no aware timestamp")
            elif available > self.decision_at:
                reasons.append(f"evidence {claim.evidence_id} is not available yet")
        return GateResult("time_travel", not reasons, tuple(reasons))

    def _contradiction(self, proposal: Proposal) -> GateResult:
        seen: dict[str, Decimal] = {}
        reasons: list[str] = []
        for claim in proposal.claims:
            if claim.value is None:
                continue
            previous = seen.get(claim.evidence_id)
            if previous is not None and abs(previous - claim.value) > claim.tolerance:
                reasons.append(f"conflicting values for {claim.evidence_id}")
            else:
                seen[claim.evidence_id] = claim.value
        return GateResult("contradiction", not reasons, tuple(reasons))

    def _adversarial(self, proposal: Proposal) -> GateResult:
        reasons: list[str] = []
        if len(proposal.opposing_case.strip()) < 10:
            reasons.append("opposing case is too weak")
        if len(proposal.invalidation.strip()) < 10:
            reasons.append("invalidation is too weak")
        return GateResult("adversarial", not reasons, tuple(reasons))

    def _statistical(self, proposal: Proposal) -> GateResult:
        if not self.statistical_required or proposal.statistical_support:
            return GateResult("statistical", True)
        return GateResult("statistical", False, ("no walk-forward support",))

    def _confidence(self, proposal: Proposal) -> GateResult:
        try:
            confidence = Decimal(str(proposal.confidence))
        except (InvalidOperation, ValueError):
            return GateResult("confidence", False, ("confidence is not numeric",))
        if not confidence.is_finite():
            return GateResult("confidence", False, ("confidence is not finite",))
        passed = confidence >= self.min_confidence
        return GateResult(
            "confidence",
            passed,
            () if passed else ("below minimum confidence",),
        )


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
