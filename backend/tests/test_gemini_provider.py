import types

import pytest

from app.config import Settings
from app.services.llm import GeminiProvider, LLMError, LLMRefusal, build_llm


def provider(resp=None, exc=None):
    p = GeminiProvider(Settings(gemini_api_key="k"))

    def gen(**kw):
        if exc:
            raise exc
        return resp
    p._client = types.SimpleNamespace(models=types.SimpleNamespace(generate_content=gen))
    return p


def resp(text="ok [1]", finish="STOP", block=None):
    return types.SimpleNamespace(
        text=text, prompt_feedback=types.SimpleNamespace(block_reason=block),
        candidates=[types.SimpleNamespace(finish_reason=finish)],
        usage_metadata=types.SimpleNamespace(prompt_token_count=1000, candidates_token_count=50, thoughts_token_count=0))


def test_success_maps_usage_and_cost():
    r = provider(resp()).generate("sys", "user")
    assert r.text == "ok [1]" and r.input_tokens == 1000 and r.output_tokens == 50 and r.estimated_cost_usd > 0


def test_safety_block_is_refusal():
    with pytest.raises(LLMRefusal):
        provider(resp(text=None, finish="FinishReason.SAFETY")).generate("s", "u")
    with pytest.raises(LLMRefusal):
        provider(resp(text=None, block="PROHIBITED_CONTENT")).generate("s", "u")


def test_api_error_becomes_llm_error_without_content():
    e = RuntimeError("boom user text")
    e.code = 429
    with pytest.raises(LLMError) as ei:
        provider(exc=e).generate("s", "secret prompt")
    assert str(ei.value) == "gemini_status_429"


def test_missing_key_and_factory(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DOCINT_LLM_PROVIDER", raising=False)
    with pytest.raises(LLMError):
        GeminiProvider(Settings())._get_client()
    assert build_llm(Settings(llm_provider="gemini")).name == "gemini"
    assert build_llm(Settings()).name == "anthropic"
    with pytest.raises(RuntimeError):
        build_llm(Settings(llm_provider="x"))
