"""Paper/live configuration isolation.

Each stage reads only its own prefixed variables; there is no generic fallback.
A paper configuration cannot point at the live endpoint, and the two stage
configurations must not share a database or credentials.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


PAPER_BASE_URL = "https://paper-api.alpaca.markets"
LIVE_BASE_URL = "https://api.alpaca.markets"
STAGES = ("paper", "live")
_EXPECTED_URL = {"paper": PAPER_BASE_URL, "live": LIVE_BASE_URL}


@dataclass(frozen=True)
class RuntimeConfig:
    stage: str
    database_dsn: str
    alpaca_key_id: str
    alpaca_secret_key: str
    alpaca_base_url: str

    def __post_init__(self) -> None:
        if self.stage not in STAGES:
            raise ValueError("stage must be paper or live")
        for name, value in (
            ("database_dsn", self.database_dsn),
            ("alpaca_key_id", self.alpaca_key_id),
            ("alpaca_secret_key", self.alpaca_secret_key),
            ("alpaca_base_url", self.alpaca_base_url),
        ):
            if not value:
                raise ValueError(f"{name} is required")
        if self.alpaca_base_url.rstrip("/") != _EXPECTED_URL[self.stage]:
            raise ValueError("alpaca_base_url does not match the selected stage")

    @property
    def is_live(self) -> bool:
        return self.stage == "live"


def load_config(env: Mapping[str, str] | None = None) -> RuntimeConfig:
    values = os.environ if env is None else env
    stage = (values.get("TRDR_STAGE") or "").strip().lower()
    if stage not in STAGES:
        raise ValueError("TRDR_STAGE must be paper or live")
    prefix = f"TRDR_{stage.upper()}_"

    def required(name: str) -> str:
        value = (values.get(prefix + name) or "").strip()
        if not value:
            raise ValueError(f"{prefix}{name} is required for stage {stage}")
        return value

    base_url = (values.get(prefix + "ALPACA_BASE_URL") or "").strip()
    return RuntimeConfig(
        stage=stage,
        database_dsn=required("DATABASE_DSN"),
        alpaca_key_id=required("ALPACA_KEY_ID"),
        alpaca_secret_key=required("ALPACA_SECRET_KEY"),
        alpaca_base_url=base_url or _EXPECTED_URL[stage],
    )


def assert_isolated(paper: RuntimeConfig, live: RuntimeConfig) -> None:
    if paper.stage != "paper" or live.stage != "live":
        raise ValueError("expected one paper and one live configuration")
    if paper.database_dsn == live.database_dsn:
        raise ValueError("paper and live must use distinct databases")
    if (
        paper.alpaca_key_id == live.alpaca_key_id
        or paper.alpaca_secret_key == live.alpaca_secret_key
    ):
        raise ValueError("paper and live must use distinct credentials")
    if paper.alpaca_base_url == live.alpaca_base_url:
        raise ValueError("paper and live endpoints must differ")
