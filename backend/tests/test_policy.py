import json

import pytest

from trdr.policy import load_policy
from trdr.sandbox import sandbox_policy


def test_policy_file_round_trips(tmp_path):
    policy = sandbox_policy("AAPL")
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy.model_dump(mode="json")))
    loaded = load_policy(path)
    assert loaded.mode == "sim"
    assert loaded.allowed_instrument_ids == ("AAPL",)


def test_policy_file_must_be_an_object(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text("[]")
    with pytest.raises(ValueError, match="JSON object"):
        load_policy(path)
