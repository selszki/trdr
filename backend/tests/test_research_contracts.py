from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from trdr.contracts import ResearchNote, StrategyVersion


def test_research_note_requires_evidence_for_a_thesis():
    with pytest.raises(ValidationError):
        ResearchNote(
            instrument_id="SEC:0000000001",
            thesis="Revenue quality improved",
            opposing_case="Cash conversion deteriorated",
            evidence_ids=[],
            created_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
            version=1,
        )


def test_strategy_version_is_immutable_after_recording():
    strategy = StrategyVersion(
        strategy_id="quality-screen",
        version=1,
        code_hash="a" * 64,
        parameters={"min_cash_conversion": "0.8"},
        created_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
    )
    with pytest.raises(ValidationError):
        strategy.parameters = {"min_cash_conversion": "0.0"}
    with pytest.raises(TypeError):
        strategy.parameters["min_cash_conversion"] = "0.0"


def test_strategy_version_serializes_immutable_parameters_for_audit():
    strategy = StrategyVersion(
        strategy_id="quality-screen",
        version=1,
        code_hash="a" * 64,
        parameters={"min_cash_conversion": "0.8"},
        created_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
    )
    assert strategy.model_dump(mode="json")["parameters"] == {"min_cash_conversion": "0.8"}
