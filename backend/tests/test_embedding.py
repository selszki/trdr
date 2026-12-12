import pytest

from trdr.embedding import (
    EmbeddingError,
    HashingEmbedder,
    OmlxEmbedder,
    embedder_from_env,
)


def cosine(left, right):
    return sum(a * b for a, b in zip(left, right))


def test_deterministic_and_normalized():
    embedder = HashingEmbedder()
    first = embedder.embed("AAPL revenue growth")
    assert first == embedder.embed("AAPL revenue growth")
    assert len(first) == 64
    assert abs(cosine(first, first) - 1.0) < 1e-9


def test_similar_texts_score_higher_than_unrelated_texts():
    embedder = HashingEmbedder()
    query = embedder.embed("AAPL revenue growth")
    close = embedder.embed("AAPL revenue growth outlook")
    far = embedder.embed("hurricane insurance losses")
    assert cosine(query, close) > cosine(query, far)


def test_embedding_inputs_are_validated():
    with pytest.raises(ValueError, match="dimensions"):
        HashingEmbedder(dimensions=4)
    with pytest.raises(ValueError, match="non-empty"):
        HashingEmbedder().embed("   ")


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json})
        return self.response


def test_omlx_embedder_posts_and_parses():
    fake = FakeClient(FakeResponse(200, {"data": [{"embedding": [0.1, 0.2, 0.3]}]}))
    embedder = OmlxEmbedder(
        base_url="http://127.0.0.1:8000/v1",
        model="bge-small",
        api_key="secret",
        client=fake,
    )
    assert embedder.embed("AAPL") == [0.1, 0.2, 0.3]
    call = fake.calls[0]
    assert call["url"] == "http://127.0.0.1:8000/v1/embeddings"
    assert call["json"] == {"model": "bge-small", "input": "AAPL"}
    assert call["headers"]["Authorization"] == "Bearer secret"


def test_omlx_errors_are_redacted():
    embedder = OmlxEmbedder(
        base_url="http://127.0.0.1:8000/v1",
        model="bge-small",
        api_key="secret",
        client=FakeClient(FakeResponse(401, {})),
    )
    with pytest.raises(EmbeddingError) as error:
        embedder.embed("AAPL")
    assert "status 401" in str(error.value)
    assert "secret" not in str(error.value)


def test_embedder_factory_falls_back_when_not_configured(monkeypatch):
    monkeypatch.delenv("OMLX_BASE_URL", raising=False)
    monkeypatch.delenv("OMLX_EMBEDDING_MODEL", raising=False)
    assert isinstance(embedder_from_env(), HashingEmbedder)

    monkeypatch.setenv("OMLX_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setenv("OMLX_EMBEDDING_MODEL", "bge-small")
    assert isinstance(embedder_from_env(), OmlxEmbedder)
