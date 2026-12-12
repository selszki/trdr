"""Verified proposal -> sized intent -> deterministic risk -> OMS.

This is the path the review found missing: a proposal is grounded against stored
observations, verified, sized, risk-checked and only then submitted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from trdr.decisions import PortfolioSnapshot, RiskPolicy
from trdr.evidence import risk_evidence, verification_evidence
from trdr.instruments import InstrumentRegistry
from trdr.journal import DecisionJournal
from trdr.oms import OrderManager
from trdr.planner import EntryPlan, PlanRejected, plan_entry
from trdr.risk import evaluate_risk
from trdr.store import ObservationStore
from trdr.verify import Proposal, VerificationMesh


@dataclass(frozen=True)
class DecisionOutcome:
    proposal_id: str
    verified: bool
    approved: bool
    reasons: tuple[str, ...]
    intent_id: str | None = None
    order_id: str | None = None
    order_status: str | None = None


class DecisionPipeline:
    def __init__(
        self,
        store: ObservationStore,
        registry: InstrumentRegistry,
        oms: OrderManager,
        policy: RiskPolicy,
        clock: Any | None = None,
        journal: DecisionJournal | None = None,
    ):
        self.store = store
        self.registry = registry
        self.oms = oms
        self.policy = policy
        self.clock = clock
        self.journal = journal or DecisionJournal(oms.conn)

    def decide(
        self,
        proposal: Proposal,
        plan: EntryPlan,
        portfolio: PortfolioSnapshot,
        *,
        actor: str = "pipeline",
    ) -> DecisionOutcome:
        instrument = plan.instrument
        self.journal.record_portfolio(portfolio)
        records = verification_evidence(
            self.store, instrument.instrument_id, plan.as_of
        )

        def entity(instrument_id: str) -> bool:
            try:
                self.registry.get(instrument_id)
            except KeyError:
                return False
            return True

        mesh = VerificationMesh(
            evidence=lambda evidence_id: records.get(evidence_id),
            entity=entity,
            decision_at=plan.as_of,
        )
        report = mesh.verify(proposal)
        if not report.approved:
            return DecisionOutcome(
                proposal_id=proposal.proposal_id,
                verified=False,
                approved=False,
                reasons=report.reasons,
            )

        try:
            intent = plan_entry(proposal, report, plan)
        except PlanRejected as exc:
            return DecisionOutcome(
                proposal_id=proposal.proposal_id,
                verified=True,
                approved=False,
                reasons=(str(exc),),
            )
        self.journal.record_intent(intent)

        contracts = risk_evidence(
            self.store, instrument.instrument_id, plan.as_of
        )
        evidence = tuple(
            contracts[evidence_id]
            for evidence_id in intent.evidence_ids
            if evidence_id in contracts
        )
        decision = evaluate_risk(
            intent, portfolio, self.policy, plan.as_of, evidence=evidence
        )
        self.journal.record_risk(decision)
        if not decision.approved:
            return DecisionOutcome(
                proposal_id=proposal.proposal_id,
                verified=True,
                approved=False,
                reasons=decision.reasons,
                intent_id=intent.intent_id,
            )

        order = self.oms.submit(
            intent,
            decision,
            actor=actor,
            portfolio=portfolio,
            policy=self.policy,
            evidence=evidence,
            equity=portfolio.equity,
            time_in_force=plan.time_in_force,
        )
        return DecisionOutcome(
            proposal_id=proposal.proposal_id,
            verified=True,
            approved=True,
            reasons=(),
            intent_id=intent.intent_id,
            order_id=order.order_id,
            order_status=order.status,
        )
