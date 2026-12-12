"""Research pipeline: structured proposal -> verification mesh -> knowledge.

The proposal source is injected (an LLM adapter lives outside this module). A
proposal enters the knowledge base only when every verification gate passes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from trdr.knowledge import KnowledgeStore
from trdr.verify import Proposal, VerificationMesh


class ProposalSource(Protocol):
    def propose(self, *, instrument_id: str) -> Proposal: ...


@dataclass(frozen=True)
class ResearchOutcome:
    proposal_id: str
    approved: bool
    reasons: tuple[str, ...]
    note_id: str | None


class ResearchPipeline:
    def __init__(
        self,
        source: ProposalSource,
        mesh: VerificationMesh,
        knowledge: KnowledgeStore,
        *,
        actor: str = "research",
    ):
        self.source = source
        self.mesh = mesh
        self.knowledge = knowledge
        self.actor = actor

    def run(
        self,
        *,
        instrument_id: str,
        available_at: datetime,
        topic: str | None = None,
    ) -> ResearchOutcome:
        proposal = self.source.propose(instrument_id=instrument_id)
        report = self.mesh.verify(proposal)
        note_id = None
        if report.approved:
            note_id = self.knowledge.add_note(
                topic=topic or proposal.thesis[:80],
                body=proposal.thesis,
                label="hypothesis",
                instrument_id=instrument_id,
                evidence_ids=tuple(
                    dict.fromkeys(
                        claim.evidence_id for claim in proposal.claims
                    )
                ),
                available_at=available_at,
                model_id=getattr(self.source, "model_id", None),
                prompt_version=getattr(self.source, "prompt_version", None),
                actor=self.actor,
            )
        return ResearchOutcome(
            proposal_id=proposal.proposal_id,
            approved=report.approved,
            reasons=report.reasons,
            note_id=note_id,
        )
