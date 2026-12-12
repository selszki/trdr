"""Deterministic offline text embedding for local retrieval.

This is a hashing bag-of-words vector, not a semantic model. It lets the
knowledge base be searched offline; a caller may still supply real embeddings.
"""

from __future__ import annotations

import hashlib
import math
import os
import re

import httpx


_TOKEN = re.compile(r"[a-z0-9]+")


class EmbeddingError(RuntimeError):
    """A redacted embedding-provider failure."""


class OpenAICompatibleEmbedder:
    """Embed text through an OpenAI-compatible ``/embeddings`` endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ):
        if not base_url or not model:
            raise ValueError("base_url and model are required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._api_key = api_key
        self._client = client
        self._timeout = timeout

    def embed(self, text: str) -> list[float]:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be non-empty")
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        body = {"model": self.model, "input": text}
        url = f"{self.base_url}/embeddings"
        try:
            if self._client is not None:
                response = self._client.post(
                    url, headers=headers, json=body, timeout=self._timeout
                )
            else:
                response = httpx.post(
                    url, headers=headers, json=body, timeout=self._timeout
                )
        except httpx.HTTPError:
            raise EmbeddingError("embedding request failed") from None
        if response.status_code >= 400:
            raise EmbeddingError(
                f"embedding request failed with status {response.status_code}"
            )
        try:
            payload = response.json()
            vector = payload["data"][0]["embedding"]
        except (KeyError, IndexError, TypeError, ValueError):
            raise EmbeddingError("embedding response is malformed") from None
        if not isinstance(vector, list) or not vector:
            raise EmbeddingError("embedding response is empty")
        values: list[float] = []
        for value in vector:
            try:
                number = float(value)
            except (TypeError, ValueError):
                raise EmbeddingError("embedding values must be numeric") from None
            if not math.isfinite(number):
                raise EmbeddingError("embedding values must be finite")
            values.append(number)
        return values


class OmlxEmbedder(OpenAICompatibleEmbedder):
    """oMLX embedding model exposed through an OpenAI-compatible endpoint."""


def embedder_from_env():
    base_url = (os.getenv("OMLX_BASE_URL") or "").strip()
    model = (os.getenv("OMLX_EMBEDDING_MODEL") or "").strip()
    if base_url and model:
        return OmlxEmbedder(
            base_url=base_url,
            model=model,
            api_key=(os.getenv("OMLX_API_KEY") or "").strip() or None,
        )
    return HashingEmbedder()


class HashingEmbedder:
    def __init__(self, dimensions: int = 64):
        if dimensions < 8:
            raise ValueError("dimensions must be at least 8")
        self.dimensions = dimensions

    def embed(self, text: str) -> list[float]:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be non-empty")
        vector = [0.0] * self.dimensions
        for token in _TOKEN.findall(text.lower()):
            digest = hashlib.sha256(token.encode()).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0:
            raise ValueError("text produced an empty embedding")
        return [value / norm for value in vector]
