import pytest

from trdr.config import (
    LIVE_BASE_URL,
    PAPER_BASE_URL,
    RuntimeConfig,
    assert_isolated,
    load_config,
)


def stage_env(stage, **overrides):
    prefix = f"TRDR_{stage.upper()}_"
    values = {
        "TRDR_STAGE": stage,
        prefix + "DATABASE_DSN": f"postgresql:///{stage}",
        prefix + "ALPACA_KEY_ID": f"{stage}-key",
        prefix + "ALPACA_SECRET_KEY": f"{stage}-secret",
    }
    values.update(overrides)
    return values


def test_paper_and_live_configs_use_their_own_prefixes():
    paper = load_config(stage_env("paper"))
    live = load_config(stage_env("live"))
    assert paper.stage == "paper" and paper.is_live is False
    assert paper.alpaca_base_url == PAPER_BASE_URL
    assert live.stage == "live" and live.is_live is True
    assert live.alpaca_base_url == LIVE_BASE_URL


def test_stage_is_required_and_validated():
    with pytest.raises(ValueError, match="paper or live"):
        load_config({})
    with pytest.raises(ValueError, match="paper or live"):
        load_config({"TRDR_STAGE": "staging"})


def test_missing_prefixed_values_fail_closed_without_a_generic_fallback():
    env = {"TRDR_STAGE": "paper", "TRDR_DATABASE_DSN": "postgresql:///generic"}
    with pytest.raises(ValueError, match="TRDR_PAPER_DATABASE_DSN"):
        load_config(env)


def test_a_paper_config_cannot_point_at_the_live_endpoint():
    env = stage_env("paper", **{"TRDR_PAPER_ALPACA_BASE_URL": LIVE_BASE_URL})
    with pytest.raises(ValueError, match="does not match"):
        load_config(env)


def test_isolation_requires_distinct_databases_credentials_and_endpoints():
    paper = load_config(stage_env("paper"))
    live = load_config(stage_env("live"))
    assert_isolated(paper, live)

    same_database = RuntimeConfig(
        stage="live",
        database_dsn=paper.database_dsn,
        alpaca_key_id="other-key",
        alpaca_secret_key="other-secret",
        alpaca_base_url=LIVE_BASE_URL,
    )
    with pytest.raises(ValueError, match="distinct databases"):
        assert_isolated(paper, same_database)

    same_credentials = RuntimeConfig(
        stage="live",
        database_dsn="postgresql:///live",
        alpaca_key_id=paper.alpaca_key_id,
        alpaca_secret_key="other-secret",
        alpaca_base_url=LIVE_BASE_URL,
    )
    with pytest.raises(ValueError, match="distinct credentials"):
        assert_isolated(paper, same_credentials)
