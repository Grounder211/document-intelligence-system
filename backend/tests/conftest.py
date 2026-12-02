import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import make_synthetic_docs as synth  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(env="dev", data_dir=tmp_path, auth_mode="dev_header", max_upload_bytes=1024 * 1024,
                    embedding_provider="hash", embedding_dimensions=64)


@pytest.fixture
def client(settings) -> TestClient:
    return TestClient(create_app(settings))


@pytest.fixture
def docs() -> dict[str, bytes]:
    return synth.all_documents()


def alice(h: dict | None = None) -> dict:
    return {"X-User-Id": "alice", **(h or {})}


def bob() -> dict:
    return {"X-User-Id": "bob"}


def upload(client, name: str, data: bytes, headers: dict, mime: str = "application/octet-stream"):
    return client.post("/api/v1/documents", files={"file": (name, data, mime)}, headers=headers)
