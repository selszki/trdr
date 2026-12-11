"""Autonomous research loop: hypothesis -> experiment -> result -> calibration.

The runner is injected; no model or strategy code is hard-coded here. An
experiment is only reported as promoted when it has enough samples and the
runner says it should be. Execution code and hard risk policy are never touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable

from trdr.knowledge import KnowledgeStore


@dataclass(frozen=True)
class ExperimentOutcome:
    metrics: dict[str, Decimal]
    sample_size: int
    verdict: str
    promoted: bool = False


ExperimentRunner = Callable[[str], ExperimentOutcome]


@dataclass(frozen=True)
class AutoResearchResult:
    hypothesis_id: str
    experiment_id: str
    status: str
    promoted: bool


class AutoResearch:
    def __init__(
        self,
        knowledge: KnowledgeStore,
        runner: ExperimentRunner,
        *,
        min_sample_size: int = 30,
    ):
        if min_sample_size < 1:
            raise ValueError("min_sample_size must be positive")
        self.knowledge = knowledge
        self.runner = runner
        self.min_sample_size = min_sample_size

    def run(self, statement: str, *, actor: str = "autoresearch") -> AutoResearchResult:
        hypothesis_id = self.knowledge.add_hypothesis(statement, actor=actor)
        experiment_id = self.knowledge.add_experiment(hypothesis_id, actor=actor)
        self.knowledge.set_experiment_status(experiment_id, "running", actor=actor)
        try:
            outcome = self.runner(statement)
        except Exception:
            self.knowledge.set_experiment_status(experiment_id, "failed", actor=actor)
            raise
        if outcome.sample_size < 0:
            raise ValueError("sample_size must not be negative")

        for metric, value in outcome.metrics.items():
            self.knowledge.record_result(
                experiment_id,
                metric,
                value,
                sample_size=outcome.sample_size,
                verdict=outcome.verdict,
                actor=actor,
            )

        promoted = (
            outcome.promoted and outcome.sample_size >= self.min_sample_size
        )
        self.knowledge.set_experiment_status(experiment_id, "succeeded", actor=actor)
        if "brier_score" in outcome.metrics:
            self.knowledge.record_calibration(
                statement,
                "experiment",
                sample_size=outcome.sample_size,
                brier_score=outcome.metrics["brier_score"],
                actor=actor,
            )
        return AutoResearchResult(
            hypothesis_id=hypothesis_id,
            experiment_id=experiment_id,
            status="succeeded",
            promoted=promoted,
        )
