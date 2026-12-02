"""Tracing seam. Records *metadata only*: ids, stage timings, token counts, cost, outcome. Never question, answer
or document text, so a trace backend cannot become a second copy of customer data.

NoopTracer is the default. LangfuseTracer activates only when LANGFUSE_* keys are configured and the `langfuse`
package is installed; it is a thin adapter and has NOT been exercised against a live Langfuse project.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Protocol

log = logging.getLogger("docint.trace")


def user_hash(owner_id: str) -> str:
    """Stable pseudonym for logs/traces so one user's activity can be correlated without exposing the id."""
    return hashlib.sha256(owner_id.encode()).hexdigest()[:10]


class Tracer(Protocol):
    def record(self, name: str, request_id: str, **attrs) -> None: ...


class LogTracer:
    """Default: one structured log line per traced operation."""

    def record(self, name: str, request_id: str, **attrs) -> None:
        log.info("trace name=%s request_id=%s %s", name, request_id, " ".join(f"{k}={v}" for k, v in sorted(attrs.items())))


class LangfuseTracer(LogTracer):
    def __init__(self, public_key: str, secret_key: str, host: str | None = None):
        from langfuse import Langfuse  # optional dependency
        self.client = Langfuse(public_key=public_key, secret_key=secret_key, host=host)

    def record(self, name: str, request_id: str, **attrs) -> None:
        super().record(name, request_id, **attrs)
        try:
            self.client.create_event(name=name, metadata={"request_id": request_id, **attrs})
        except Exception:  # observability must never break a request
            log.warning("langfuse_export_failed request_id=%s", request_id)


def build_tracer(settings) -> Tracer:
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        try:
            return LangfuseTracer(settings.langfuse_public_key, settings.langfuse_secret_key.get_secret_value(),
                                  settings.langfuse_host)
        except ImportError:
            log.warning("langfuse keys set but package not installed; using log tracer")
    return LogTracer()
