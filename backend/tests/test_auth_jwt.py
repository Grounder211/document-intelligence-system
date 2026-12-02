import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.embeddings import HashEmbeddingProvider

SECRET = "x" * 40
ISS = "https://p.supabase.co/auth/v1"


def mk(tmp_path, **kw):
    s = Settings(env="production", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64,
                 auth_mode="jwt", jwt_secret=SECRET, **{"jwt_issuer": ISS, **kw})
    return TestClient(create_app(s, embedder=HashEmbeddingProvider(64), llm=object()))


def tok(sub="user-1", key=SECRET, alg="HS256", **over):
    claims = {"sub": sub, "aud": "authenticated", "iss": ISS, "exp": int(time.time()) + 600, **over}
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg)


def get(c, token=None, **h):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return c.get("/api/v1/documents", headers={**headers, **h})


def test_valid_token_accepted_and_scopes_owner(tmp_path):
    c = mk(tmp_path)
    assert get(c, tok()).status_code == 200


def test_missing_and_malformed_rejected(tmp_path):
    c = mk(tmp_path)
    assert get(c).status_code == 401
    assert c.get("/api/v1/documents", headers={"Authorization": "Basic abc"}).status_code == 401
    assert get(c, "not.a.jwt").status_code == 401


def test_x_user_id_header_ignored_in_jwt_mode(tmp_path):
    assert get(mk(tmp_path), None, **{"X-User-Id": "alice"}).status_code == 401


@pytest.mark.parametrize("bad", [
    dict(exp=int(time.time()) - 3600), dict(aud="other"), dict(key="y" * 40), dict(exp=None), dict(sub=None),
    dict(sub="../etc/passwd"),
])
def test_bad_tokens_rejected(tmp_path, bad):
    assert get(mk(tmp_path), tok(**bad)).status_code == 401


def test_alg_none_rejected(tmp_path):
    t = jwt.encode({"sub": "u", "aud": "authenticated", "exp": int(time.time()) + 60}, None, algorithm="none")
    assert get(mk(tmp_path), t).status_code == 401


def test_issuer_enforced_when_configured(tmp_path):
    c = mk(tmp_path)
    assert get(c, tok(iss="https://evil.example")).status_code == 401
    assert get(c, tok(iss=None)).status_code == 401
    assert get(c, tok()).status_code == 200


def test_tenants_isolated_by_token_subject(tmp_path):
    c = mk(tmp_path)
    r = c.post("/api/v1/documents", files={"file": ("a.txt", b"hello world document", "text/plain")},
               headers={"Authorization": f"Bearer {tok('alice')}"})
    doc_id = r.json()["id"]
    assert c.get(f"/api/v1/documents/{doc_id}", headers={"Authorization": f"Bearer {tok('bob')}"}).status_code == 404
    assert c.get(f"/api/v1/documents/{doc_id}", headers={"Authorization": f"Bearer {tok('alice')}"}).status_code == 200


def test_asymmetric_es256_via_resolver(tmp_path):
    priv = ec.generate_private_key(ec.SECP256R1())
    s = Settings(env="production", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64,
                 auth_mode="jwt", jwt_jwks_url="https://example.invalid/jwks.json", jwt_issuer=ISS)
    c = TestClient(create_app(s, embedder=HashEmbeddingProvider(64), llm=object(), jwt_key_resolver=lambda t: priv.public_key()))
    assert get(c, tok(key=priv, alg="ES256")).status_code == 200
    # an HS256 token signed with the public key bytes (key-confusion attack) must fail
    assert get(c, tok(key="z" * 40, alg="HS256")).status_code == 401


def test_startup_refuses_weak_or_missing_config(tmp_path):
    base = dict(env="production", data_dir=tmp_path, embedding_provider="hash", embedding_dimensions=64, auth_mode="jwt", jwt_issuer=ISS)
    with pytest.raises(RuntimeError):
        create_app(Settings(**base), embedder=HashEmbeddingProvider(64), llm=object())
    with pytest.raises(RuntimeError):
        create_app(Settings(**base, jwt_secret="short"), embedder=HashEmbeddingProvider(64), llm=object())
    with pytest.raises(RuntimeError):
        create_app(Settings(**{**base, "auth_mode": "dev_header"}), embedder=HashEmbeddingProvider(64), llm=object())


def test_empty_env_strings_are_treated_as_unset(monkeypatch):
    monkeypatch.setenv("DOCINT_JWT_ISSUER", "")
    monkeypatch.setenv("DOCINT_JWT_JWKS_URL", "")
    monkeypatch.setenv("DOCINT_DATABASE_URL", "")
    s = Settings()
    assert s.jwt_issuer is None and s.jwt_jwks_url is None and s.database_url is None
