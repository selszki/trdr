import pytest

from trdr.service import altdata_schedules, sandbox_schedule


FORM4 = {
    "TRDR_FORM4_URL": "https://www.sec.gov/Archives/edgar/data/320193/form4.xml",
    "TRDR_FORM4_INSTRUMENT_ID": "AAPL",
    "TRDR_FORM4_FILED_DATE": "2024-05-02",
    "TRDR_SEC_USER_AGENT": "trdr test contact@example.org",
}


def test_no_configuration_means_no_altdata_schedules():
    assert altdata_schedules({}) == []


def test_form4_schedule_is_built_from_a_complete_group():
    schedules = altdata_schedules(FORM4)
    assert [schedule.job_type for schedule in schedules] == ["ingest-form4"]
    assert schedules[0].payload["instrument_id"] == "AAPL"
    assert schedules[0].interval_seconds == 86_400


def test_form4_partial_configuration_fails_closed():
    with pytest.raises(ValueError, match="form4 schedule requires"):
        altdata_schedules({"TRDR_FORM4_URL": FORM4["TRDR_FORM4_URL"]})
    with pytest.raises(ValueError, match="TRDR_SEC_USER_AGENT"):
        altdata_schedules(
            {key: value for key, value in FORM4.items() if key != "TRDR_SEC_USER_AGENT"}
        )


def test_form4_discovery_schedule_is_built_from_a_complete_group():
    env = {
        "TRDR_FORM4_DISCOVERY_CIK": "320193",
        "TRDR_FORM4_DISCOVERY_INSTRUMENT_ID": "AAPL",
        "TRDR_SEC_USER_AGENT": "trdr test contact@example.org",
        "TRDR_FORM4_DISCOVERY_LIMIT": "10",
    }
    schedules = altdata_schedules(env)
    assert schedules[0].job_type == "ingest-form4-discovery"
    assert schedules[0].payload == {
        "cik": "320193",
        "instrument_id": "AAPL",
        "limit": 10,
    }
    with pytest.raises(ValueError, match="CIK"):
        altdata_schedules({"TRDR_FORM4_DISCOVERY_CIK": "320193"})


def test_congress_schedule_requires_source_credentials():
    env = {
        "TRDR_CONGRESS_INSTRUMENT_ID": "MACRO:CONGRESS",
        "TRDR_CONGRESS_BASE_URL": "https://api.example.test",
        "TRDR_CONGRESS_API_KEY": "secret",
        "TRDR_CONGRESS_CHAMBER": "senate",
    }
    schedules = altdata_schedules(env)
    assert schedules[0].job_type == "ingest-congress"
    assert schedules[0].payload == {
        "instrument_id": "MACRO:CONGRESS",
        "chamber": "senate",
    }
    with pytest.raises(ValueError, match="BASE_URL and API_KEY"):
        altdata_schedules(
            {"TRDR_CONGRESS_INSTRUMENT_ID": "MACRO:CONGRESS"}
        )


def test_sandbox_schedule_is_optional_and_fails_closed_when_partial():
    assert sandbox_schedule({}) is None
    schedule = sandbox_schedule(
        {
            "TRDR_SANDBOX_INSTRUMENT_ID": "AAPL",
            "TRDR_SANDBOX_TIMEFRAME": "1Day",
            "TRDR_SANDBOX_INTERVAL_SECONDS": "3600",
            "TRDR_SANDBOX_LOOKBACK": "10",
        }
    )
    assert schedule is not None
    assert schedule.job_type == "sandbox-run"
    assert schedule.interval_seconds == 3600
    assert schedule.payload["instrument_id"] == "AAPL"
    assert schedule.payload["lookback"] == 10
    assert schedule.payload["holding_hours"] == 120

    with pytest.raises(ValueError, match="INSTRUMENT_ID"):
        sandbox_schedule({"TRDR_SANDBOX_INTERVAL_SECONDS": "60"})


def test_apify_mention_schedule_parses_input_and_requires_a_token():
    env = {
        "TRDR_APIFY_ACTOR_ID": "owner/actor",
        "TRDR_APIFY_PLATFORM": "twitter",
        "TRDR_APIFY_QUERY": "AAPL",
        "TRDR_APIFY_INSTRUMENT_ID": "AAPL",
        "TRDR_APIFY_INPUT_JSON": '{"maxItems": 10}',
        "APIFY_TOKEN": "token",
    }
    schedules = altdata_schedules(env)
    assert schedules[0].job_type == "ingest-apify-mentions"
    assert schedules[0].payload["input"] == {"maxItems": 10}
    with pytest.raises(ValueError, match="APIFY_TOKEN"):
        altdata_schedules(
            {key: value for key, value in env.items() if key != "APIFY_TOKEN"}
        )


def test_apify_companies_schedule_and_validation():
    env = {
        "TRDR_APIFY_COMPANIES_ACTOR_ID": "owner/crunchbase",
        "TRDR_APIFY_COMPANIES_TOPIC": "crunchbase",
        "APIFY_TOKEN": "token",
    }
    schedules = altdata_schedules(env)
    assert schedules[0].job_type == "ingest-apify-companies"
    assert schedules[0].payload["topic_prefix"] == "crunchbase"

    with pytest.raises(ValueError, match="valid JSON"):
        altdata_schedules(
            env | {"TRDR_APIFY_COMPANIES_INPUT_JSON": "not-json"}
        )
    with pytest.raises(ValueError, match="positive"):
        altdata_schedules(env | {"TRDR_APIFY_COMPANIES_INTERVAL_SECONDS": "0"})
