"""Load an owner risk policy from a JSON file.

Decimal values must be JSON strings so no binary float enters a policy.
"""

from __future__ import annotations

import json
from pathlib import Path

from trdr.decisions import RiskPolicy


def load_policy(path: str | Path) -> RiskPolicy:
    data = json.loads(Path(path).read_text())
    if not isinstance(data, dict):
        raise ValueError("policy file must contain a JSON object")
    for name in ("allowed_instrument_ids", "market_weekdays"):
        if isinstance(data.get(name), list):
            data[name] = tuple(data[name])
    return RiskPolicy.model_validate(data)
