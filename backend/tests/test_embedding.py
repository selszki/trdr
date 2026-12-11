import pytest

from trdr.embedding import HashingEmbedder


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
