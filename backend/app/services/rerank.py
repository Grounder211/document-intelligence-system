"""Optional reranking of retrieved candidates. Off by default; cross-encoders cost latency but sharpen precision."""
from typing import Protocol

from app.models import SearchHit


class Reranker(Protocol):
    def rerank(self, query: str, hits: list[SearchHit]) -> list[SearchHit]: ...


class NoopReranker:
    def rerank(self, query: str, hits: list[SearchHit]) -> list[SearchHit]:
        return hits


class CrossEncoderReranker:
    """Local cross-encoder (fastembed/ONNX). Scores (query, passage) pairs jointly, unlike bi-encoder retrieval."""

    def __init__(self, model: str, cache_dir=None):
        self.model_name, self._cache = model, str(cache_dir) if cache_dir else None
        self._model = None

    def rerank(self, query: str, hits: list[SearchHit]) -> list[SearchHit]:
        if len(hits) < 2:
            return hits
        if self._model is None:
            from fastembed.rerank.cross_encoder import TextCrossEncoder
            self._model = TextCrossEncoder(self.model_name, cache_dir=self._cache)
        scores = list(self._model.rerank(query, [h.text for h in hits]))
        return [h for _, h in sorted(zip(scores, hits), key=lambda t: t[0], reverse=True)]
