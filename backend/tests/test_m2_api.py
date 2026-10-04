from fastapi.testclient import TestClient

from trdr.api import create_app


def test_owner_watchlist_retains_unresolved_companies_without_trade_authority():
    client = TestClient(create_app())
    response = client.get('/api/v1/watchlist')
    assert response.status_code == 200
    body = response.json()
    assert body['watch_only'] is True
    assert len(body['companies']) == 16
    assert {c['name'] for c in body['companies']} >= {'Openarm', 'Astron motors', 'Twelve (opus twelve)'}
    assert len({c['id'] for c in body['companies']}) == 16
    assert all(c['status'] == 'watching' and c['identity_status'] == 'unverified' and c['instrument_id'] is None for c in body['companies'])
    body['companies'][0]['instrument_id'] = 'arbitrary'
    assert client.get('/api/v1/watchlist').json()['companies'][0]['instrument_id'] is None


def test_replay_endpoint_is_reproducible_and_explicitly_synthetic():
    client = TestClient(create_app())
    first = client.get('/api/v1/replay')
    assert first.status_code == 200
    assert first.json() == client.get('/api/v1/replay').json()
    body = first.json()
    assert body['demo'] is True
    assert body['execution_enabled'] is False
    assert len(body['ideas']) >= 3
    assert body['journal']
    assert body['portfolio']
    assert body['timeline']


def test_m2_read_routes_expose_no_execution_or_configuration_mutation():
    client = TestClient(create_app())
    for path in ['/api/v1/replay', '/api/v1/watchlist', '/api/v1/orders', '/api/v1/trade-intents']:
        assert client.post(path, json={}).status_code in {404, 405}


def test_replay_evidence_route_reconstructs_synthetic_source():
    import hashlib
    client = TestClient(create_app())
    replay = client.get('/api/v1/replay').json()
    evidence = replay['ideas'][0]['evidence'][0]
    source = client.get(evidence['source_url'])
    assert source.status_code == 200
    body = source.json()
    assert body['evidence_id'] == evidence['evidence_id']
    assert body['synthetic'] is True
    assert hashlib.sha256(body['payload'].encode()).hexdigest() == evidence['source_hash']
    assert body['source_hash'] == evidence['source_hash']
    assert client.get('/api/v1/replay/evidence/not-present').status_code == 404
