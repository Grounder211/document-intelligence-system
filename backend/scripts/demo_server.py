"""DEMO ONLY: runs the real API (real local embeddings, real retrieval) with a stand-in "LLM" that quotes the top
retrieved sources instead of calling Claude. Lets you try the UI without an API key. Not for production."""
import re
import sys
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.llm import LLMResult  # noqa: E402


class QuotingDemoLLM:
    name = "demo-quoting"

    def generate(self, system, user, max_tokens=None):
        srcs = re.findall(r'<source id="(\d+)"[^>]*>\n(.*?)\n</source>', user, flags=re.S)
        parts = [f"{' '.join(t.split())[:180]} [{i}]" for i, t in srcs[:2]]
        return LLMResult("(demo model, no Claude call) Closest passages: " + " ... ".join(parts), "demo-quoting", 0, 0, 1.0, 0.0)


if __name__ == "__main__":
    s = Settings(env="dev", data_dir=Path(__file__).resolve().parents[1] / "data" / "demo")
    uvicorn.run(create_app(s, llm=QuotingDemoLLM()), host="127.0.0.1", port=8000, log_level="warning")
