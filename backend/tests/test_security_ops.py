import logging

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.embeddings import HashEmbeddingProvider
from app.services.ratelimit import RateLimiter
from tests.conftest import alice, bob, upload
from tests.test_rag import FakeLLM


def mk(tmp_path, llm=None, **kw):
    s = Settings(env="dev", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64, rag_min_score=0.2, **kw)
    return TestClient(create_app(s, embedder=HashEmbeddingProvider(64), llm=llm or FakeLLM()))


def test_rate_limiter_window_and_per_user():
    t = [0.0]
    rl = RateLimiter({"ask": 2}, 60, clock=lambda: t[0])
    assert rl.check("a", "ask") is None and rl.check("a", "ask") is None
    wait = rl.check("a", "ask")
    assert wait is not None and 0 < wait <= 60
    assert rl.check("b", "ask") is None  # other users unaffected
    t[0] = 61
    assert rl.check("a", "ask") is None  # window slid
    assert RateLimiter({"ask": 0}).check("a", "ask") is None  # 0 disables


def test_ask_rate_limited_with_retry_after(tmp_path):
    c = mk(tmp_path, rate_limit_ask_per_min=2)
    codes = [c.post("/api/v1/ask", json={"question": "hello there"}, headers=alice()).status_code for _ in range(3)]
    assert codes[:2] == [200, 200] and codes[2] == 429
    r = c.post("/api/v1/ask", json={"question": "hello"}, headers=alice())
    assert r.headers["Retry-After"].isdigit() and r.json()["detail"]["code"] == "rate_limited"
    assert c.post("/api/v1/ask", json={"question": "hello"}, headers=bob()).status_code == 200


def test_upload_rate_limited(tmp_path):
    c = mk(tmp_path, rate_limit_upload_per_min=1)
    assert c.post("/api/v1/documents", files={"file": ("a.txt", b"first document text", "text/plain")}, headers=alice()).status_code == 202
    assert c.post("/api/v1/documents", files={"file": ("b.txt", b"second document text", "text/plain")}, headers=alice()).status_code == 429


def test_unauthenticated_requests_do_not_consume_limits_or_crash(tmp_path):
    c = mk(tmp_path, rate_limit_ask_per_min=1)
    assert c.post("/api/v1/ask", json={"question": "hi"}).status_code == 401


def test_security_headers_and_request_id_sanitised(tmp_path):
    r = mk(tmp_path).get("/health", headers={"X-Request-ID": "bad id\nINJECT"})
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert "\n" not in r.headers["X-Request-ID"] and "INJECT" not in r.headers["X-Request-ID"]


def test_cors_only_for_allow_listed_origins(tmp_path):
    c = mk(tmp_path, cors_origins=["https://app.example.com"])
    ok = c.get("/health", headers={"Origin": "https://app.example.com"})
    bad = c.get("/health", headers={"Origin": "https://evil.example"})
    assert ok.headers.get("access-control-allow-origin") == "https://app.example.com"
    assert "access-control-allow-origin" not in bad.headers


SECRET_TEXT = "ZEBRA-CONFIDENTIAL-CLAUSE-7731"


def test_logs_and_traces_never_contain_document_or_question_text(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    c = mk(tmp_path, llm=FakeLLM(reply=f"Answer mentions {SECRET_TEXT} [1]"))
    body = f"Contract note. {SECRET_TEXT} must stay private. Payment terms are net thirty days.".encode()
    upload(c, "n.txt", body, alice())
    c.post("/api/v1/ask", json={"question": f"what about {SECRET_TEXT}? payment terms"}, headers=alice())
    c.post("/api/v1/ask", json={"question": f"total of all invoices {SECRET_TEXT}"}, headers=alice())
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert SECRET_TEXT not in logged
    assert "trace name=ask" in logged and "tokens_in=100" in logged
    assert "user=alice" not in logged


def test_unhandled_error_returns_generic_500_without_details(tmp_path):
    c = mk(tmp_path)
    c.app.state.repo.list = lambda owner: (_ for _ in ()).throw(RuntimeError("db password=hunter2"))
    r = TestClient(c.app, raise_server_exceptions=False).get("/api/v1/documents", headers=alice())
    assert r.status_code == 500 and "hunter2" not in r.text and r.json()["detail"]["code"] == "internal_error"
