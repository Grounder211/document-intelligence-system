"""Print top retrieval similarity for relevant vs irrelevant questions (real local model, synthetic docs)."""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent)); sys.path.insert(0, str(Path(__file__).parents[1]))
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
import make_synthetic_docs as synth

class Echo:
    name = "echo"
    def generate(self, system, user, max_tokens=None):
        from app.services.llm import LLMResult
        return LLMResult("ok [1]", "echo", 0, 0, 0, 0)

with tempfile.TemporaryDirectory() as d:
    s = Settings(env="dev", data_dir=Path(d), rag_min_score=0.0)
    c = TestClient(create_app(s, llm=Echo()))
    for name, data in synth.all_documents().items():
        c.post("/api/v1/documents", files={"file": (name, data)}, headers={"X-User-Id": "u"})
    app = c.app
    def top(q):
        v = app.state.embedder.embed_query(q)
        h = app.state.repo.search_chunks("u", v, k=1)
        return (round(h[0].similarity, 3), h[0].filename) if h else None
    print("RELEVANT")
    for q in ["What is the total amount due on invoice INV-2026-001?", "Who is the customer on invoice INV-2026-002?",
              "When is invoice INV-2026-003 due?", "What are the payment terms?", "Which law governs the agreement?",
              "How long is the termination notice period?", "What was the VAT on the Contoso invoice?"]:
        print(" ", top(q), q)
    print("IRRELEVANT")
    for q in ["What is the capital of France?", "How do I bake sourdough bread?", "Who won the 2022 World Cup?",
              "Explain quantum entanglement", "What is the weather in Dublin tomorrow?", "Write me a poem about the sea"]:
        print(" ", top(q), q)
