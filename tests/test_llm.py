"""Unit tests for F03: Production LLM Runtime, Structured Repair, Retries, Telemetry & SmartMockLLM."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import BaseModel, Field, ValidationError

import agent.llm as llm_mod
from agent.llm import (
    AnthropicLLM,
    LLMProvider,
    LLMResponse,
    LLMUsage,
    MockLLM,
    OllamaLLM,
    OpenAILLM,
    SmartMockLLM,
    _OpenAICompatibleLLM,
    estimate_cost_usd,
    extract_json_payload,
    get_llm_provider,
    is_retryable_error,
)
from config import Settings
from models.schemas import BrandKit, ProductBrief

REPO_ROOT = Path(__file__).resolve().parents[1]


class _StatusError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class _NestedItem(BaseModel):
    label: str
    kind: Literal["hook", "cta"]


class _SampleOutput(BaseModel):
    title: str
    score: int = Field(ge=0, le=100)
    tags: list[str]
    item: _NestedItem
    note: str | None = None


class _ScriptedProvider(LLMProvider):
    name = "scripted"

    def __init__(self, responses: list[str | Exception], settings: Settings | None = None) -> None:
        super().__init__(settings or Settings(llm_fallback_provider="mock"))
        self._model = "scripted-v1"
        self._responses = list(responses)
        self.prompts: list[str] = []
        self.calls = 0

    def _next(self, prompt: str) -> LLMResponse:
        self.prompts.append(prompt)
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        item = self._responses[idx]
        if isinstance(item, Exception):
            raise item
        usage = LLMUsage(
            input_tokens=100,
            output_tokens=50,
            latency_ms=12.5,
            estimated_cost_usd=0.001,
            attempts=1,
            provider=self.name,
            model=self._model,
        )
        return LLMResponse(text=item, usage=usage)

    def complete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        return self._next(prompt)

    async def acomplete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        return self._next(prompt)


# ---------------------------------------------------------------------------
# 1. Provider Factory & Lazy Import Invariant (INV-1)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("alias", ["mock", "", "dry-run", "dry_run", "MOCK"])
def test_get_llm_provider_mock_aliases(alias):
    provider = get_llm_provider(Settings(llm_provider=alias))
    assert isinstance(provider, SmartMockLLM)
    assert isinstance(provider, MockLLM)
    assert provider.name == "mock"
    assert provider.model == "smart-mock-v2"


def test_get_llm_provider_unknown_raises():
    with pytest.raises(ValueError, match="Unknown LLM_PROVIDER"):
        get_llm_provider(Settings(llm_provider="nonexistent"))


def test_missing_api_keys_raise():
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        get_llm_provider(Settings(llm_provider="anthropic", anthropic_api_key=""))
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        get_llm_provider(Settings(llm_provider="openai", openai_api_key=""))


def test_lazy_import_invariant_subprocess():
    code = (
        "import sys; "
        "from config import Settings; "
        "from agent.llm import get_llm_provider; "
        "from models.schemas import BrandKit; "
        "p = get_llm_provider(Settings(llm_provider='mock')); "
        "assert 'mock' in p.complete('hello'); "
        "assert p.complete_with_meta('hello').usage.provider == 'mock'; "
        "kit, usage = p.complete_structured('brand', BrandKit); "
        "assert isinstance(kit, BrandKit); "
        "assert 'anthropic' not in sys.modules, 'anthropic was eagerly imported!'; "
        "assert 'openai' not in sys.modules, 'openai was eagerly imported!'; "
        "print('LAZY_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env={"PYTHONPATH": str(REPO_ROOT / "src")},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "LAZY_OK" in proc.stdout


# ---------------------------------------------------------------------------
# 2. SmartMockLLM Determinism & Structured Output
# ---------------------------------------------------------------------------


async def test_smart_mock_complete_and_async_contain_mock():
    mock = MockLLM()
    en_text = mock.complete("Build a strategy for coffee beans")
    ar_text = mock.complete("اصنع خطة إعلانية لمتجر قهوة مختصة")
    async_text = await mock.complete_async("hi")

    assert "mock" in en_text.lower()
    assert "mock" in ar_text.lower()
    assert "حتمية" in ar_text
    assert "mock" in async_text.lower()

    resp = mock.complete_with_meta("Audit this campaign", json_mode=True)
    assert isinstance(resp, LLMResponse)
    parsed = json.loads(resp.text)
    assert parsed["provider"] == "mock"
    assert parsed["task"] == "audit"
    assert resp.usage.provider == "mock"
    assert resp.usage.model == "smart-mock-v2"
    assert resp.usage.estimated_cost_usd == 0.0
    assert resp.usage.fallback_used is False


def test_smart_mock_complete_structured_with_fallback_fn():
    mock = SmartMockLLM()
    expected = _SampleOutput(
        title="Custom",
        score=95,
        tags=["a"],
        item=_NestedItem(label="L1", kind="hook"),
    )
    result, usage = mock.complete_structured("prompt", _SampleOutput, fallback_fn=lambda: expected)
    assert result == expected
    assert usage.fallback_used is False
    assert usage.attempts == 1
    assert usage.provider == "mock"


def test_smart_mock_complete_structured_without_fallback_fn():
    mock = SmartMockLLM()
    sample, usage = mock.complete_structured("generate structured item", _SampleOutput)
    assert isinstance(sample, _SampleOutput)
    assert sample.item.kind == "hook"
    assert usage.fallback_used is False

    # Optional fields with INV-2 defaults remain preserved on BrandKit and ProductBrief.
    kit, _ = mock.complete_structured("brand", BrandKit)
    brief, _ = mock.complete_structured("product", ProductBrief)
    assert "(اسم متجرك)" in kit.brand_name
    assert "(اسم منتجك)" in brief.product_name


# ---------------------------------------------------------------------------
# 3. JSON Extraction Edge Cases
# ---------------------------------------------------------------------------


def test_extract_json_payload_edge_cases():
    assert extract_json_payload('{"a": 1}') == {"a": 1}
    assert extract_json_payload("[1, 2, 3]") == [1, 2, 3]

    fenced = 'Sure! Here is your JSON:\n```json\n{"ok": true, "n": 2}\n```\nHope that helps.'
    assert extract_json_payload(fenced) == {"ok": True, "n": 2}

    bare_fenced = 'Result:\n```\n{"x": [1, 2,]}\n```'
    assert extract_json_payload(bare_fenced) == {"x": [1, 2]}

    stray_braces = 'Note: replace {brand} or {unclosed before sending. Payload: {"copy": "Use {brand} [now]! \\"quoted\\"", "ok": true}'
    assert extract_json_payload(stray_braces) == {"copy": 'Use {brand} [now]! "quoted"', "ok": True}

    trailing_commas = '{"a": [1, 2,], "b": "keep,}",}'
    assert extract_json_payload(trailing_commas) == {"a": [1, 2], "b": "keep,}"}

    arabic_bom = '\ufeff{"title": "قهوة مختصة", "cta": "اطلب الآن"}'
    assert extract_json_payload(arabic_bom) == {"title": "قهوة مختصة", "cta": "اطلب الآن"}

    with pytest.raises(json.JSONDecodeError):
        extract_json_payload("")
    with pytest.raises(json.JSONDecodeError):
        extract_json_payload("Plain prose without any JSON at all.")


# ---------------------------------------------------------------------------
# 4. Structured Output Repair Loop (Sync & Async)
# ---------------------------------------------------------------------------


def test_complete_structured_repair_loop_recovers():
    valid_json = json.dumps(
        {
            "title": "Launch Plan",
            "score": 91,
            "tags": ["coffee"],
            "item": {"label": "H1", "kind": "hook"},
        }
    )
    provider = _ScriptedProvider(
        [
            "not json {",
            json.dumps({"title": "Launch Plan", "score": 999, "tags": ["coffee"]}),  # score > 100 & missing item
            valid_json,
        ]
    )
    result, usage = provider.complete_structured("Build output", _SampleOutput, max_repair_attempts=2)
    assert result.title == "Launch Plan"
    assert result.score == 91
    assert provider.calls == 3
    assert usage.attempts == 3
    assert usage.input_tokens == 300
    assert usage.output_tokens == 150
    assert usage.fallback_used is False
    # Second repair prompt should contain Pydantic validation error locations.
    assert "score" in provider.prompts[2]
    assert "item" in provider.prompts[2]


async def test_acomplete_structured_repair_loop_recovers():
    valid_json = json.dumps(
        {
            "title": "Async Plan",
            "score": 88,
            "tags": ["async"],
            "item": {"label": "C1", "kind": "cta"},
        }
    )
    provider = _ScriptedProvider(["broken", valid_json])
    result, usage = await provider.acomplete_structured("Build async", _SampleOutput, max_repair_attempts=2)
    assert result.title == "Async Plan"
    assert usage.attempts == 2
    assert usage.fallback_used is False


def test_complete_structured_exhausted_repairs_uses_fallback_fn():
    provider = _ScriptedProvider(["bad1", "bad2", "bad3"])
    fallback_obj = _SampleOutput(
        title="Fallback",
        score=80,
        tags=["fb"],
        item=_NestedItem(label="FB", kind="cta"),
    )
    result, usage = provider.complete_structured(
        "Build",
        _SampleOutput,
        fallback_fn=lambda: fallback_obj,
        max_repair_attempts=2,
    )
    assert result == fallback_obj
    assert provider.calls == 3
    assert usage.attempts == 3
    assert usage.fallback_used is True
    assert "fallback_fn" in usage.warning


def test_complete_structured_fallback_disabled_raises():
    provider = _ScriptedProvider(
        ["bad1", "bad2"],
        settings=Settings(llm_fallback_provider="none"),
    )
    with pytest.raises((json.JSONDecodeError, ValidationError)):
        provider.complete_structured("Build", _SampleOutput, max_repair_attempts=1)


# ---------------------------------------------------------------------------
# 5. Retry Logic & Transient vs Non-Retryable Errors (Sync & Async)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_StatusError("rate limit", 429), True),
        (_StatusError("internal", 500), True),
        (_StatusError("bad gw", 502), True),
        (_StatusError("unavailable", 503), True),
        (_StatusError("overloaded", 529), True),
        (_StatusError("bad req", 400), False),
        (_StatusError("unauth", 401), False),
        (_StatusError("forbidden", 403), False),
        (_StatusError("not found", 404), False),
        (_StatusError("unprocessable", 422), False),
        (TimeoutError("timed out"), True),
        (ConnectionError("conn reset"), True),
        (RuntimeError("empty choices"), False),
        (ValueError("bad value"), False),
    ],
)
def test_is_retryable_error_classification(exc, expected):
    assert is_retryable_error(exc) is expected


def _openai_response(text: str = "ok", prompt_tokens: int = 120, completion_tokens: int = 80):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )


def test_transient_errors_retry_and_succeed(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(llm_mod.time, "sleep", lambda d: sleeps.append(d))

    provider = OpenAILLM(Settings(llm_provider="openai", openai_api_key="sk-test", llm_max_retries=2))
    mock_create = MagicMock(
        side_effect=[
            _StatusError("rate limited", 429),
            _StatusError("server error", 503),
            _openai_response("Recovered!"),
        ]
    )
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)))

    resp = provider.complete_with_meta("hello")
    assert resp.text == "Recovered!"
    assert mock_create.call_count == 3
    assert resp.usage.attempts == 3
    assert len(sleeps) == 2
    assert all(d > 0 for d in sleeps)


@pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422])
def test_non_retryable_errors_never_retry(monkeypatch, status_code):
    sleeps: list[float] = []
    monkeypatch.setattr(llm_mod.time, "sleep", lambda d: sleeps.append(d))

    provider = OpenAILLM(Settings(llm_provider="openai", openai_api_key="sk-test", llm_max_retries=3))
    mock_create = MagicMock(side_effect=_StatusError("client error", status_code))
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)))

    with pytest.raises(_StatusError):
        provider.complete_with_meta("hello")
    assert mock_create.call_count == 1
    assert sleeps == []


def test_exhausted_retries_trigger_structured_fallback(monkeypatch):
    monkeypatch.setattr(llm_mod.time, "sleep", lambda _: None)
    provider = OpenAILLM(
        Settings(llm_provider="openai", openai_api_key="sk-test", llm_max_retries=1, llm_fallback_provider="mock")
    )
    mock_create = MagicMock(side_effect=_StatusError("down", 503))
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)))

    fallback_obj = _SampleOutput(
        title="RecoveredViaFallback",
        score=85,
        tags=["ok"],
        item=_NestedItem(label="H", kind="hook"),
    )
    result, usage = provider.complete_structured("prompt", _SampleOutput, fallback_fn=lambda: fallback_obj)
    assert result == fallback_obj
    assert mock_create.call_count == 2  # 1 initial + 1 retry
    assert usage.fallback_used is True
    assert "503" in usage.warning or "down" in usage.warning


async def test_async_retry_transient_and_non_retryable(monkeypatch):
    sleeps: list[float] = []

    async def _fake_sleep(d: float) -> None:
        sleeps.append(d)

    monkeypatch.setattr(llm_mod.asyncio, "sleep", _fake_sleep)

    provider = OpenAILLM(Settings(llm_provider="openai", openai_api_key="sk-test", llm_max_retries=2))
    async_create = AsyncMock(side_effect=[TimeoutError("timeout"), _openai_response("Async OK")])
    provider._async_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=async_create)))

    resp = await provider.acomplete_with_meta("hello")
    assert resp.text == "Async OK"
    assert async_create.await_count == 2
    assert resp.usage.attempts == 2
    assert len(sleeps) == 1

    # Non-retryable 401 raises immediately with 1 call.
    async_fail = AsyncMock(side_effect=_StatusError("unauthorized", 401))
    provider._async_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=async_fail)))
    with pytest.raises(_StatusError):
        await provider.acomplete_with_meta("hello")
    assert async_fail.await_count == 1


# ---------------------------------------------------------------------------
# 6. Provider-Specific Behavior & Guards
# ---------------------------------------------------------------------------


def test_openai_and_ollama_empty_choices_guard():
    for provider in (
        OpenAILLM(Settings(llm_provider="openai", openai_api_key="sk-test", llm_max_retries=2)),
        OllamaLLM(Settings(llm_provider="ollama", llm_max_retries=2)),
    ):
        provider._retry_base_delay = 0.0
        mock_create = MagicMock(return_value=SimpleNamespace(choices=[], usage=None))
        provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)))
        with pytest.raises(RuntimeError, match="empty choices"):
            provider.complete_with_meta("hello")
        assert mock_create.call_count == 1


def test_openai_json_mode_sets_response_format_and_timeout():
    settings = Settings(
        llm_provider="openai",
        openai_api_key="sk-test",
        model_name="gpt-4o-mini",
        llm_timeout_seconds=17.5,
        llm_max_tokens=2048,
        llm_temperature=0.3,
    )
    provider = OpenAILLM(settings)
    assert provider._client.max_retries == 0

    mock_create = MagicMock(return_value=_openai_response('{"ok": true}', prompt_tokens=1_000_000, completion_tokens=500_000))
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)))

    resp = provider.complete_with_meta("give json", json_mode=True)
    call_kwargs = mock_create.call_args.kwargs
    assert call_kwargs["response_format"] == {"type": "json_object"}
    assert call_kwargs["timeout"] == 17.5
    assert call_kwargs["max_tokens"] == 2048
    assert call_kwargs["temperature"] == 0.3
    assert resp.usage.input_tokens == 1_000_000
    assert resp.usage.output_tokens == 500_000
    assert resp.usage.estimated_cost_usd == pytest.approx(0.15 + 0.30, rel=1e-6)


def test_ollama_uses_shared_openai_compatible_base_and_zero_cost():
    provider = OllamaLLM(Settings(llm_provider="ollama"))
    assert isinstance(provider, _OpenAICompatibleLLM)
    assert provider.model == "llama3.1"

    mock_create = MagicMock(return_value=_openai_response("local reply", prompt_tokens=5000, completion_tokens=2000))
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)))
    resp = provider.complete_with_meta("hi")
    assert resp.text == "local reply"
    assert resp.usage.estimated_cost_usd == 0.0
    assert resp.usage.provider == "ollama"


def test_anthropic_max_tokens_from_settings_timeout_and_usage():
    settings = Settings(
        llm_provider="anthropic",
        anthropic_api_key="sk-ant-test",
        llm_timeout_seconds=22.0,
    )
    provider = AnthropicLLM(settings)
    assert provider._client.max_retries == 0

    fake_msg = SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", text="ignore me"),
            SimpleNamespace(type="text", text="Hello "),
            SimpleNamespace(type="text", text="world"),
        ],
        usage=SimpleNamespace(input_tokens=1_000_000, output_tokens=1_000_000),
    )
    mock_create = MagicMock(return_value=fake_msg)
    provider._client = SimpleNamespace(messages=SimpleNamespace(create=mock_create))

    resp = provider.complete_with_meta("hello", json_mode=True)
    call_kwargs = mock_create.call_args.kwargs
    assert call_kwargs["max_tokens"] == 4096  # from Settings default, NOT hardcoded 1024
    assert call_kwargs["timeout"] == 22.0
    assert "json" in call_kwargs["system"].lower()
    assert resp.text == "Hello world"
    assert resp.usage.input_tokens == 1_000_000
    assert resp.usage.output_tokens == 1_000_000
    assert resp.usage.estimated_cost_usd == pytest.approx(18.0, rel=1e-6)


# ---------------------------------------------------------------------------
# 7. Telemetry & Cost Accounting
# ---------------------------------------------------------------------------


def test_estimate_cost_usd_prefix_priority():
    assert estimate_cost_usd("gpt-4o-mini-2024-07-18", 1_000_000, 1_000_000, provider="openai") == pytest.approx(0.75)
    assert estimate_cost_usd("gpt-4o-2024-11-20", 1_000_000, 1_000_000, provider="openai") == pytest.approx(12.50)
    assert estimate_cost_usd("claude-3-5-sonnet-latest", 1_000_000, 1_000_000, provider="anthropic") == pytest.approx(18.00)
    assert estimate_cost_usd("gpt-4o", 1_000_000, 1_000_000, provider="ollama") == 0.0
    assert estimate_cost_usd("gpt-4o", 1_000_000, 1_000_000, provider="mock") == 0.0
    assert estimate_cost_usd("unknown-model", 1_000_000, 1_000_000, provider="openai") == 0.0


def test_llm_usage_merge_and_to_dict():
    u1 = LLMUsage(
        input_tokens=100,
        output_tokens=50,
        latency_ms=10.5,
        estimated_cost_usd=0.001,
        attempts=1,
        fallback_used=False,
        provider="openai",
        model="gpt-4o-mini",
        warning="warn1",
    )
    u2 = LLMUsage(
        input_tokens=200,
        output_tokens=75,
        latency_ms=20.25,
        estimated_cost_usd=0.002,
        attempts=2,
        fallback_used=True,
        provider="openai",
        model="gpt-4o-mini",
        warning="warn2",
    )
    merged = u1.merge(u2)
    assert merged.input_tokens == 300
    assert merged.output_tokens == 125
    assert merged.total_tokens == 425
    assert merged.latency_ms == pytest.approx(30.75)
    assert merged.estimated_cost_usd == pytest.approx(0.003)
    assert merged.attempts == 3
    assert merged.fallback_used is True
    assert merged.warning == "warn1; warn2"

    as_dict = merged.to_dict()
    assert json.loads(json.dumps(as_dict))["total_tokens"] == 425
