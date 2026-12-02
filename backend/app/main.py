import logging
import re
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import aliases, ask, documents, invoices
from app.config import Settings, get_settings
from app.repositories.documents import SqliteDocumentRepository
from app.services.embeddings import EmbeddingProvider, build_embedder
from app.services.extraction.base import NullOcrEngine
from app.services.observability import build_tracer
from app.services.ratelimit import RateLimiter
from app.services.llm import LLMProvider, build_llm
from app.services.rag import RagService
from app.services.rerank import CrossEncoderReranker, NoopReranker
from app.services.storage import LocalFileStorage

log = logging.getLogger("docint.http")
_REQ_ID = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def create_app(settings: Settings | None = None, embedder: EmbeddingProvider | None = None,
               llm: LLMProvider | None = None, jwt_key_resolver=None) -> FastAPI:
    settings = settings or get_settings()
    if settings.auth_mode == "dev_header" and settings.env != "dev":
        raise RuntimeError("auth_mode=dev_header is only allowed when DOCINT_ENV=dev")

    if settings.auth_mode not in ("dev_header", "jwt"):
        raise RuntimeError(f"unknown auth_mode {settings.auth_mode!r}")

    if settings.auth_mode == "jwt" and settings.env != "dev" and not settings.jwt_issuer:
        raise RuntimeError("auth_mode=jwt outside dev requires DOCINT_JWT_ISSUER (prevents tokens from other projects)")

    app = FastAPI(title="Document Intelligence API", version="0.1.0")
    app.state.settings = settings
    if settings.auth_mode == "jwt":
        from app.services.auth import JwtVerifier
        app.state.jwt = JwtVerifier(settings, jwt_key_resolver)
    if settings.database_url:
        from app.repositories.postgres import PostgresDocumentRepository
        app.state.repo = PostgresDocumentRepository(settings.database_url, settings.embedding_dimensions)
    else:
        app.state.repo = SqliteDocumentRepository(settings.db_path)
    app.state.storage = LocalFileStorage(settings.upload_dir)
    app.state.ocr = NullOcrEngine()
    app.state.embedder = embedder or build_embedder(settings)
    reranker = CrossEncoderReranker(settings.rerank_model, settings.model_cache_dir) if settings.rerank_enabled else NoopReranker()

    app.state.limiter = RateLimiter({"ask": settings.rate_limit_ask_per_min, "upload": settings.rate_limit_upload_per_min})
    app.state.tracer = build_tracer(settings)
    app.state.rag = RagService(app.state.repo, app.state.embedder, llm or build_llm(settings), settings, reranker,
                              app.state.tracer)
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "PATCH", "DELETE"],
                           allow_headers=["Authorization", "Content-Type", "X-Request-ID"], expose_headers=["X-Request-ID", "Retry-After"])

    @app.middleware("http")
    async def request_middleware(request: Request, call_next):
        # Client-supplied ids are accepted only if they look like ids, so they cannot inject into logs.
        rid = request.headers.get("X-Request-ID", "")
        request.state.request_id = rid if _REQ_ID.match(rid) else uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("request_crashed request_id=%s method=%s", request.state.request_id, request.method)
            response = JSONResponse({"detail": {"code": "internal_error", "message": "Internal server error."}}, 500)
        response.headers["X-Request-ID"] = request.state.request_id
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        # Path + status + latency only: no query string, headers, bodies or document text.
        log.info("request request_id=%s method=%s path=%s status=%d ms=%.0f", request.state.request_id, request.method,
                 request.url.path, response.status_code, (time.perf_counter() - t0) * 1000)
        return response

    @app.get("/health")
    def health():
        return {"status": "ok"}

    app.include_router(documents.router)
    app.include_router(ask.router)
    app.include_router(invoices.router)
    app.include_router(aliases.router)
    return app




def app_factory() -> FastAPI:  # uvicorn app.main:app_factory --factory
    return create_app()
