import json
from decimal import Decimal

import pytest

from trdr.llm import (
    HttpStructuredModel,
    JsonProposalSource,
    LLMError,
    ModelConfig,
    PROPOSAL_SCHEMA,
    proposal_from_payload,
)


def payload():
    return {
        "proposal_id": "p1",
        "instrument_id": "AAPL",
        "thesis": "Revenue growth and expanding margins support a long thesis.",
        "opposing_case": "Demand could slow and margins could compress next year.",
        "invalidation": "Exit if revenue growth falls below five percent.",
        "alternatives": ["hold cash"],
        "claims": [
            {
                "text": "Revenue is 100",
                "evidence_id": "e1",
                "value": "100",
                "tolerance": "0.5",
            }
        ],
        "statistical_support": True,
        "confidence": "0.8",
    }


class FakeResponse:
    def __init__(self, status_code, body, content=None):
        self.status_code = status_code
        self._body = body
        self._content = content

    def json(self):
        return self._body


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append(
            {"url": url, "headers": headers, "json": json, "timeout": timeout}
        )
        return self.response


def model_response(value, fenced=False):
    content = json.dumps(value)
    if fenced:
        content = "```json\n" + content + "\n```"
    return FakeResponse(
        200,
        {"choices": [{"message": {"content": content}}]},
    )


def config():
    return ModelConfig(
        base_url="https://model.test/v1",
        api_key="secret-key",
        model="test-model",
        prompt_version="prompt-v1",
    )


def test_proposal_payload_becomes_a_typed_proposal():
    proposal = proposal_from_payload(payload())
    assert proposal.proposal_id == "p1"
    assert proposal.claims[0].value == Decimal("100")
    assert proposal.claims[0].tolerance == Decimal("0.5")
    assert proposal.confidence == Decimal("0.8")
    assert proposal.statistical_support is True


def test_proposal_payload_missing_fields_or_bad_numbers_fail():
    broken = payload()
    del broken["thesis"]
    with pytest.raises(LLMError, match="missing thesis"):
        proposal_from_payload(broken)
    with pytest.raises(LLMError, match="claim value"):
        proposal_from_payload(
            payload() | {"claims": [{"text": "x", "evidence_id": "e1", "value": "NaN"}]}
        )


def test_http_model_posts_a_strict_structured_request():
    fake = FakeClient(model_response(payload()))
    model = HttpStructuredModel(config(), client=fake)
    result = model.complete(system="system", prompt="prompt", schema=PROPOSAL_SCHEMA)
    assert result["instrument_id"] == "AAPL"
    call = fake.calls[0]
    assert call["url"] == "https://model.test/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer secret-key"
    assert call["json"]["model"] == "test-model"
    assert call["json"]["temperature"] == 0
    assert call["json"]["response_format"]["type"] == "json_schema"
    assert call["json"]["messages"][0]["role"] == "system"


def test_fenced_json_is_accepted():
    fake = FakeClient(model_response(payload(), fenced=True))
    model = HttpStructuredModel(config(), client=fake)
    assert model.complete(system="s", prompt="p", schema=PROPOSAL_SCHEMA)["proposal_id"] == "p1"


def test_model_errors_are_redacted():
    fake = FakeClient(FakeResponse(401, {"error": "no"}))
    model = HttpStructuredModel(config(), client=fake)
    with pytest.raises(LLMError) as error:
        model.complete(system="s", prompt="p", schema=PROPOSAL_SCHEMA)
    assert "status 401" in str(error.value)
    assert "secret-key" not in str(error.value)


def test_non_json_content_and_missing_content_fail():
    fake = FakeClient(FakeResponse(200, {"choices": [{"message": {"content": "not json"}}]}))
    model = HttpStructuredModel(config(), client=fake)
    with pytest.raises(LLMError, match="not valid JSON"):
        model.complete(system="s", prompt="p", schema=PROPOSAL_SCHEMA)

    fake = FakeClient(FakeResponse(200, {}))
    model = HttpStructuredModel(config(), client=fake)
    with pytest.raises(LLMError, match="missing content"):
        model.complete(system="s", prompt="p", schema=PROPOSAL_SCHEMA)


def test_source_returns_a_proposal_and_rejects_instrument_changes():
    model = HttpStructuredModel(config(), client=FakeClient(model_response(payload())))
    source = JsonProposalSource(model)
    assert source.model_id == "test-model"
    assert source.prompt_version == "prompt-v1"
    assert source.propose(instrument_id="AAPL").instrument_id == "AAPL"

    changed = payload() | {"instrument_id": "MSFT"}
    model = HttpStructuredModel(config(), client=FakeClient(model_response(changed)))
    with pytest.raises(LLMError, match="changed the requested instrument"):
        JsonProposalSource(model).propose(instrument_id="AAPL")


def test_model_config_is_validated():
    with pytest.raises(ValueError, match="api_key"):
        ModelConfig(
            base_url="https://model.test",
            api_key="",
            model="m",
            prompt_version="p",
        )
