"""LLM provider interface + hosted Claude implementation."""
import time
from dataclasses import dataclass
from typing import Protocol

from app.config import Settings


class LLMError(Exception):
    """Provider unavailable / misconfigured / failed. Message is safe to log (no prompt content)."""


class LLMRefusal(Exception):
    """The model's safety classifiers declined the request."""


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    estimated_cost_usd: float


class LLMProvider(Protocol):
    name: str

    def generate(self, system: str, user: str, max_tokens: int | None = None) -> LLMResult: ...


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, settings: Settings):
        self.s = settings
        self._client = None  # lazy so the app starts (and tests run) without credentials

    def _get_client(self):
        if self._client is None:
            import anthropic
            key = self.s.anthropic_api_key.get_secret_value() if self.s.anthropic_api_key else None
            self._client = anthropic.Anthropic(api_key=key, max_retries=2, timeout=120.0)  # key=None -> SDK env/profile lookup
        return self._client

    def generate(self, system: str, user: str, max_tokens: int | None = None) -> LLMResult:
        import anthropic
        client = self._get_client()
        params = dict(
            model=self.s.llm_model, max_tokens=max_tokens or self.s.llm_max_tokens, system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.s.llm_effort},
        )
        started = time.perf_counter()
        try:
            if self.s.llm_refusal_fallback:
                resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **params)
            else:
                resp = client.messages.create(**params)
        except anthropic.APIStatusError as exc:
            raise LLMError(f"anthropic_status_{exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("anthropic_connection_error") from exc
        except Exception as exc:  # e.g. missing credentials raised by the SDK
            raise LLMError(f"anthropic_{type(exc).__name__}") from exc
        latency = (time.perf_counter() - started) * 1000
        if resp.stop_reason == "refusal":
            raise LLMRefusal(getattr(getattr(resp, "stop_details", None), "category", None) or "refusal")
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        tin = resp.usage.input_tokens + (getattr(resp.usage, "cache_read_input_tokens", 0) or 0)
        tout = resp.usage.output_tokens
        cost = (tin * self.s.llm_price_in_per_mtok + tout * self.s.llm_price_out_per_mtok) / 1e6
        return LLMResult(text, resp.model, tin, tout, latency, cost)


class GeminiProvider:
    """Google Gemini via the google-genai SDK. Same contract as AnthropicProvider."""
    name = "gemini"

    def __init__(self, settings: Settings):
        self.s = settings
        self._client = None

    def _get_client(self):
        if self._client is None:
            from google import genai
            key = self.s.gemini_api_key.get_secret_value() if self.s.gemini_api_key else None
            if not key:
                raise LLMError("gemini_missing_api_key")
            self._client = genai.Client(api_key=key)
        return self._client

    def generate(self, system: str, user: str, max_tokens: int | None = None) -> LLMResult:
        from google.genai import types
        client = self._get_client()
        cfg = types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=max_tokens or self.s.llm_max_tokens,
            thinking_config=types.ThinkingConfig(thinking_budget=self.s.gemini_thinking_budget)
            if self.s.gemini_thinking_budget is not None else None)
        started = time.perf_counter()
        for attempt in range(3):  # transient overload (429/500/503/504): retry twice with backoff, then give up
            try:
                resp = client.models.generate_content(model=self.s.gemini_model, contents=user, config=cfg)
                break
            except Exception as exc:
                code = getattr(exc, "code", None)
                if code in (429, 500, 503, 504) and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise LLMError(f"gemini_status_{code}" if code else f"gemini_{type(exc).__name__}") from exc
        latency = (time.perf_counter() - started) * 1000
        block = getattr(getattr(resp, "prompt_feedback", None), "block_reason", None)
        cand = (getattr(resp, "candidates", None) or [None])[0]
        reason = str(getattr(cand, "finish_reason", "") or "")
        if block or any(x in reason for x in ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII")):
            raise LLMRefusal(str(block or reason))
        text = (resp.text or "").strip()
        u = getattr(resp, "usage_metadata", None)
        tin = getattr(u, "prompt_token_count", 0) or 0
        tout = (getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0)
        cost = (tin * self.s.gemini_price_in_per_mtok + tout * self.s.gemini_price_out_per_mtok) / 1e6
        return LLMResult(text, self.s.gemini_model, tin, tout, latency, cost)


def build_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "gemini":
        return GeminiProvider(settings)
    if settings.llm_provider == "anthropic":
        return AnthropicProvider(settings)
    raise RuntimeError(f"unknown llm_provider {settings.llm_provider!r}")
