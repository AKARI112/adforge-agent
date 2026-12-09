"""LLM providers: Anthropic, OpenAI/Codex-compatible, Ollama, offline mock.

Selected via ``LLM_PROVIDER`` (mock | anthropic | openai | ollama) in ``.env``.
Live SDKs are imported lazily so mock mode needs no API credits or keys.
"""
from __future__ import annotations

import asyncio

from config import Settings


class _AsyncMixin:
    async def complete_async(self, prompt: str, system: str = "") -> str:
        return await asyncio.to_thread(self.complete, prompt, system)


class MockLLM(_AsyncMixin):
    """Deterministic offline provider used for tests and dry runs."""

    name = "mock"

    def complete(self, prompt: str, system: str = "") -> str:
        return (
            "[mock] Structured draft generated offline. The plan, tool results "
            "and bilingual assets were produced deterministically without live "
            "API credits. Configure LLM_PROVIDER=anthropic or openai for "
            "model-written copy."
        )


class AnthropicLLM(_AsyncMixin):
    name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for LLM_PROVIDER=anthropic")
        from anthropic import Anthropic  # lazy import

        self._client = Anthropic(api_key=settings.anthropic_api_key)
        self._model = settings.model_name or "claude-3-5-sonnet-latest"

    def complete(self, prompt: str, system: str = "") -> str:
        message = self._client.messages.create(
            model=self._model,
            max_tokens=1024,
            system=system or "You are CommercePulse AI, an e-commerce marketing agent.",
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(
            block.text for block in message.content if getattr(block, "type", "") == "text"
        )


class OpenAILLM(_AsyncMixin):
    """OpenAI and Codex-compatible endpoints (optional OPENAI_BASE_URL)."""

    name = "openai"

    def __init__(self, settings: Settings) -> None:
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required for LLM_PROVIDER=openai")
        from openai import OpenAI  # lazy import

        kwargs = {"api_key": settings.openai_api_key}
        if settings.openai_base_url:
            kwargs["base_url"] = settings.openai_base_url
        self._client = OpenAI(**kwargs)
        self._model = settings.model_name or "gpt-4o-mini"

    def complete(self, prompt: str, system: str = "") -> str:
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {
                    "role": "system",
                    "content": system
                    or "You are CommercePulse AI, an e-commerce marketing agent.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        return response.choices[0].message.content or ""


class OllamaLLM(_AsyncMixin):
    """Local Ollama server via its OpenAI-compatible endpoint."""

    name = "ollama"

    def __init__(self, settings: Settings) -> None:
        from openai import OpenAI  # lazy import

        self._client = OpenAI(api_key="ollama", base_url=settings.ollama_base_url)
        self._model = settings.ollama_model or settings.model_name or "llama3.1"

    def complete(self, prompt: str, system: str = "") -> str:
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system",
                 "content": system or "You are CommercePulse AI, an e-commerce marketing agent."},
                {"role": "user", "content": prompt},
            ],
        )
        return response.choices[0].message.content or ""


def get_llm_provider(settings: Settings | None = None):
    settings = settings or Settings.from_env()
    provider = settings.llm_provider
    if provider == "anthropic":
        return AnthropicLLM(settings)
    if provider == "openai":
        return OpenAILLM(settings)
    if provider == "ollama":
        return OllamaLLM(settings)
    if provider in ("mock", "", "dry-run", "dry_run"):
        return MockLLM()
    raise ValueError(f"Unknown LLM_PROVIDER: {provider!r} (use mock|anthropic|openai|ollama)")
