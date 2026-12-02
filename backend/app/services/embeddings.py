"""Embedding provider interface.

Swap providers by config (DOCINT_EMBEDDING_PROVIDER) without touching pipeline code. Vector dimension is a
property of the model and must match the pgvector column, so it is checked on every call.
"""
import hashlib
import math
import re
from pathlib import Path
from typing import Protocol

from app.config import Settings


class EmbeddingError(Exception):
    pass


class EmbeddingProvider(Protocol):
    name: str
    dimensions: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedProvider:
    """Local ONNX model via fastembed. No API key and no document text leaves the machine."""

    def __init__(self, model: str, dimensions: int, cache_dir: Path | None = None):
        self.name, self.dimensions = model, dimensions
        self._cache_dir = str(cache_dir) if cache_dir else None
        self._model = None  # lazy: loading takes seconds, don't pay it at import/startup

    def _load(self):
        if self._model is None:
            from fastembed import TextEmbedding
            self._model = TextEmbedding(self.name, cache_dir=self._cache_dir)
        return self._model

    def _check(self, vectors: list[list[float]]) -> list[list[float]]:
        for v in vectors:
            if len(v) != self.dimensions:
                raise EmbeddingError(f"model {self.name} returned {len(v)} dims, expected {self.dimensions}")
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return self._check([[float(x) for x in v] for v in self._load().passage_embed(texts)])

    def embed_query(self, text: str) -> list[float]:
        # bge models use a different (query) prompt than for passages; fastembed handles it here.
        return self._check([[float(x) for x in v] for v in self._load().query_embed(text)])[0]


class HashEmbeddingProvider:
    """Deterministic bag-of-words hashing embedder. TEST-ONLY: fast, offline, and word-overlap aware,
    but not semantic. Never use for real retrieval quality."""

    def __init__(self, dimensions: int = 64):
        self.name, self.dimensions = f"hash-{dimensions}", dimensions
        self.calls = 0  # number of texts embedded, lets tests verify dedupe

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dimensions
        for tok in re.findall(r"\w+", text.lower()):
            h = int.from_bytes(hashlib.md5(tok.encode()).digest()[:4], "big")
            v[h % self.dimensions] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += len(texts)
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


def build_embedder(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_provider == "fastembed":
        return FastEmbedProvider(settings.embedding_model, settings.embedding_dimensions, settings.model_cache_dir)
    if settings.embedding_provider == "hash":
        if settings.env != "dev":
            raise RuntimeError("the 'hash' embedding provider is test-only and refused outside env=dev")
        return HashEmbeddingProvider(settings.embedding_dimensions)
    raise RuntimeError(f"unknown embedding provider '{settings.embedding_provider}'")
