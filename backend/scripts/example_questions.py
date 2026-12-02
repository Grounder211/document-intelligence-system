"""Runs example questions against the synthetic invoices (no network, no LLM) and prints the real outputs."""
import logging
import pathlib
import tempfile

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.embeddings import HashEmbeddingProvider

logging.disable(logging.CRITICAL)


class NoLLM:
    name = "none"

    def generate(self, *a, **k):
        raise RuntimeError("LLM not called")


QUESTIONS = ["What is the total amount due on invoice INV-2026-001?", "When is invoice INV-2026-002 due?",
             "What is the total of all invoices?", "How much did we invoice Contoso?", "How many invoices do I have?",
             "Which is the largest EUR invoice?", "Which invoices are overdue?"]

if __name__ == "__main__":
    d = pathlib.Path(tempfile.mkdtemp())
    c = TestClient(create_app(Settings(env="dev", data_dir=d, embedding_provider="hash", embedding_dimensions=64),
                              embedder=HashEmbeddingProvider(64), llm=NoLLM()))
    H = {"X-User-Id": "alice"}
    for f in sorted(pathlib.Path("../sample_docs").glob("INV-*.pdf")):
        assert c.post("/api/v1/documents", files={"file": (f.name, f.read_bytes(), "application/pdf")}, headers=H).status_code < 300
    for q in QUESTIONS:
        b = c.post("/api/v1/ask", json={"question": q}, headers=H).json()
        print(f"Q: {q}\n[{b['method']}, abstained={b['abstained']}, timings_ms={b['timings_ms']}]\n{b['answer']}\n")
