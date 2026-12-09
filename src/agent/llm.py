"""Production LLM runtime: Anthropic, OpenAI/Codex-compatible, Ollama, and SmartMockLLM.

Selected via ``LLM_PROVIDER`` (mock | anthropic | openai | ollama) in ``.env``.
Live SDKs are imported lazily so mock mode needs no API credits or keys (INV-1).
"""
from __future__ import annotations

import asyncio
import enum
import json
import random
import re
import time
from dataclasses import dataclass, replace
from typing import Annotated, Any, Callable, Literal, TypeVar, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticUndefined

from config import Settings

__all__ = [
    "LLMUsage",
    "LLMResponse",
    "LLMProvider",
    "SmartMockLLM",
    "MockLLM",
    "AnthropicLLM",
    "OpenAILLM",
    "OllamaLLM",
    "extract_json_payload",
    "estimate_cost_usd",
    "is_retryable_error",
    "get_llm_provider",
]

T = TypeVar("T", bound=BaseModel)

DEFAULT_SYSTEM_PROMPT = "You are AdForge, an e-commerce marketing agent."
_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", flags=re.DOTALL)

# USD per 1M (input, output) tokens. Matched exact-first, then longest prefix.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "claude-3-5-sonnet": (3.00, 15.00),
    "claude-3-7-sonnet": (3.00, 15.00),
    "claude-sonnet-4": (3.00, 15.00),
    "claude-3-5-haiku": (0.80, 4.00),
    "claude-3-opus": (15.00, 75.00),
    "claude-opus-4": (15.00, 75.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1": (2.00, 8.00),
    "o3-mini": (1.10, 4.40),
    "o1-mini": (1.10, 4.40),
    "o1": (15.00, 60.00),
}
_SORTED_PRICING_KEYS = tuple(sorted(MODEL_PRICING_PER_1M.keys(), key=len, reverse=True))

_NON_RETRYABLE_STATUS_CODES = frozenset({400, 401, 403, 404, 422})
_RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504, 529})
_NON_RETRYABLE_CLASS_NAMES = frozenset(
    {
        "BadRequestError",
        "AuthenticationError",
        "PermissionDeniedError",
        "NotFoundError",
        "UnprocessableEntityError",
        "ValueError",
        "TypeError",
    }
)
_RETRYABLE_CLASS_NAMES = frozenset(
    {
        "APITimeoutError",
        "APIConnectionError",
        "RateLimitError",
        "InternalServerError",
        "TimeoutException",
        "ConnectError",
        "ReadTimeout",
        "WriteTimeout",
        "ConnectTimeout",
        "PoolTimeout",
        "RemoteProtocolError",
        "NetworkError",
    }
)


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    attempts: int = 1
    fallback_used: bool = False
    provider: str = "mock"
    model: str = "smart-mock-v2"
    warning: str = ""

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "latency_ms": round(self.latency_ms, 2),
            "estimated_cost_usd": round(self.estimated_cost_usd, 6),
            "attempts": self.attempts,
            "fallback_used": self.fallback_used,
            "provider": self.provider,
            "model": self.model,
            "warning": self.warning,
        }

    def merge(self, other: "LLMUsage") -> "LLMUsage":
        warnings = [w for w in (self.warning, other.warning) if w]
        return LLMUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            latency_ms=round(self.latency_ms + other.latency_ms, 2),
            estimated_cost_usd=round(self.estimated_cost_usd + other.estimated_cost_usd, 6),
            attempts=self.attempts + other.attempts,
            fallback_used=self.fallback_used or other.fallback_used,
            provider=other.provider or self.provider,
            model=other.model or self.model,
            warning="; ".join(warnings),
        )


@dataclass
class LLMResponse:
    text: str
    usage: LLMUsage
    parsed: BaseModel | dict[str, Any] | list[Any] | None = None


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int, provider: str = "") -> float:
    """Estimate USD cost for a completion using exact or longest-prefix model pricing."""
    if provider.strip().lower() in ("mock", "ollama"):
        return 0.0
    in_tok = max(0, int(input_tokens or 0))
    out_tok = max(0, int(output_tokens or 0))
    if in_tok == 0 and out_tok == 0:
        return 0.0
    normalized = (model or "").strip().lower()
    if not normalized:
        return 0.0

    rates = MODEL_PRICING_PER_1M.get(normalized)
    if rates is None:
        for prefix in _SORTED_PRICING_KEYS:
            if normalized.startswith(prefix):
                rates = MODEL_PRICING_PER_1M[prefix]
                break
    if rates is None:
        return 0.0
    in_rate, out_rate = rates
    return round((in_tok * in_rate + out_tok * out_rate) / 1_000_000.0, 6)


def is_retryable_error(exc: BaseException) -> bool:
    """Classify transient vs non-retryable provider errors without importing SDKs."""
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        if status_code in _NON_RETRYABLE_STATUS_CODES:
            return False
        if status_code in _RETRYABLE_STATUS_CODES:
            return True
        if 400 <= status_code < 500:
            return False
        if status_code >= 500:
            return True

    mro_names = {cls.__name__ for cls in type(exc).__mro__}
    if mro_names & _NON_RETRYABLE_CLASS_NAMES:
        return False
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if mro_names & _RETRYABLE_CLASS_NAMES:
        return True
    return False


def _compute_backoff(attempt: int, base_delay: float = 0.5, max_delay: float = 8.0) -> float:
    if base_delay <= 0:
        return 0.0
    delay = min(max_delay, base_delay * (2**attempt))
    return delay * random.uniform(0.75, 1.25)


def _retry_sync(
    fn: Callable[[], Any],
    *,
    max_retries: int,
    base_delay: float = 0.5,
) -> tuple[Any, int]:
    total_attempts = max(0, max_retries) + 1
    for attempt in range(total_attempts):
        try:
            return fn(), attempt + 1
        except Exception as exc:
            if attempt >= total_attempts - 1 or not is_retryable_error(exc):
                raise
            delay = _compute_backoff(attempt, base_delay=base_delay)
            if delay > 0:
                time.sleep(delay)
    raise RuntimeError("Retry loop terminated unexpectedly")  # pragma: no cover


async def _retry_async(
    fn: Callable[[], Any],
    *,
    max_retries: int,
    base_delay: float = 0.5,
) -> tuple[Any, int]:
    total_attempts = max(0, max_retries) + 1
    for attempt in range(total_attempts):
        try:
            return await fn(), attempt + 1
        except Exception as exc:
            if attempt >= total_attempts - 1 or not is_retryable_error(exc):
                raise
            delay = _compute_backoff(attempt, base_delay=base_delay)
            if delay > 0:
                await asyncio.sleep(delay)
    raise RuntimeError("Retry loop terminated unexpectedly")  # pragma: no cover


def _strip_trailing_commas(text: str) -> str:
    """Remove trailing commas before '}' or ']' outside JSON string literals."""
    out: list[str] = []
    in_string = False
    escape = False
    length = len(text)
    i = 0
    while i < length:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == ",":
            j = i + 1
            while j < length and text[j] in " \t\r\n":
                j += 1
            if j < length and text[j] in "}]":
                i += 1
                continue

        out.append(ch)
        i += 1
    return "".join(out)


def _scan_balanced_json_candidates(text: str) -> list[str]:
    """Scan string-aware balanced {...} and [...] substrings from prose."""
    candidates: list[str] = []
    length = len(text)
    i = 0
    while i < length:
        ch = text[i]
        if ch not in "{[":
            i += 1
            continue

        stack: list[str] = ["}" if ch == "{" else "]"]
        in_string = False
        escape = False
        j = i + 1
        matched_end: int | None = None

        while j < length:
            c = text[j]
            if in_string:
                if escape:
                    escape = False
                elif c == "\\":
                    escape = True
                elif c == '"':
                    in_string = False
            else:
                if c == '"':
                    in_string = True
                elif c == "{":
                    stack.append("}")
                elif c == "[":
                    stack.append("]")
                elif c in "}]":
                    if stack and stack[-1] == c:
                        stack.pop()
                        if not stack:
                            matched_end = j + 1
                            break
                    else:
                        break
            j += 1

        if matched_end is not None:
            candidates.append(text[i:matched_end])
            i = matched_end
        else:
            i += 1
    return candidates


def extract_json_payload(text: str) -> Any:
    """Extract and parse a JSON object/array from raw or markdown-wrapped LLM output."""
    if not isinstance(text, str):
        raise json.JSONDecodeError("Expected string LLM response", str(text), 0)
    cleaned = text.lstrip("\ufeff").strip()
    if not cleaned:
        raise json.JSONDecodeError("Empty LLM response", text, 0)

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    for block in _FENCE_RE.findall(cleaned):
        candidate = block.strip()
        if not candidate:
            continue
        for variant in (candidate, _strip_trailing_commas(candidate)):
            try:
                return json.loads(variant)
            except json.JSONDecodeError:
                continue

    try:
        return json.loads(_strip_trailing_commas(cleaned))
    except json.JSONDecodeError:
        pass

    for candidate in _scan_balanced_json_candidates(cleaned):
        for variant in (candidate, _strip_trailing_commas(candidate)):
            try:
                return json.loads(variant)
            except json.JSONDecodeError:
                continue

    raise json.JSONDecodeError("No valid JSON payload found in LLM response", cleaned, 0)


def _approx_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


def _build_structured_system(system: str, schema: type[BaseModel]) -> str:
    schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
    base = (system or DEFAULT_SYSTEM_PROMPT).strip()
    return (
        f"{base}\n\n"
        "Respond with ONLY a single valid JSON object matching this JSON Schema "
        f"(no markdown fences, no commentary):\n{schema_json}"
    )


def _build_repair_prompt(original_prompt: str, previous_output: str, exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        errors = exc.errors(include_url=False)[:8]
        details = "; ".join(
            f"{'.'.join(str(part) for part in err.get('loc', ())) or '<root>'}: {err.get('msg', '')}"
            for err in errors
        )
    else:
        details = f"{type(exc).__name__}: {exc}"
    snippet = (previous_output or "")[:1200]
    return (
        f"Original request:\n{original_prompt}\n\n"
        f"Your previous response failed JSON/schema validation with:\n{details}\n\n"
        f"Previous output (truncated):\n{snippet}\n\n"
        "Return ONLY a corrected, valid JSON object conforming strictly to the required schema."
    )


def _synthesize_value(annotation: Any, field_name: str, is_arabic: bool, depth: int = 0) -> Any:
    if depth > 4:
        return None
    origin = get_origin(annotation)
    args = get_args(annotation)

    if origin is Annotated and args:
        return _synthesize_value(args[0], field_name, is_arabic, depth)

    if origin is Literal and args:
        return args[0]

    if origin is Union or str(origin) == "types.UnionType":
        non_none = [arg for arg in args if arg is not type(None)]
        if non_none:
            return _synthesize_value(non_none[0], field_name, is_arabic, depth)
        return None

    if isinstance(annotation, type):
        if issubclass(annotation, enum.Enum):
            members = list(annotation)
            return members[0].value if members else ""
        if issubclass(annotation, BaseModel):
            return _synthesize_schema_dict(annotation, is_arabic=is_arabic, depth=depth + 1)
        if annotation is bool:
            return True
        if annotation is int:
            return 1
        if annotation is float:
            return 1.0
        if annotation is str:
            lower = field_name.lower()
            if "url" in lower:
                return "https://example.com/product"
            if "color" in lower:
                return "#111827"
            if is_arabic and lower not in ("id", "variant_id", "campaign_id", "platform", "language"):
                return f"مسودة_{field_name}"
            return f"mock_{field_name}"

    if origin in (list, tuple, set):
        if args:
            return [_synthesize_value(args[0], field_name, is_arabic, depth + 1)]
        return []
    if origin is dict:
        return {}
    return f"mock_{field_name}"


def _synthesize_schema_dict(schema: type[BaseModel], *, is_arabic: bool = False, depth: int = 0) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for field_name, field_info in schema.model_fields.items():
        has_default = field_info.default is not PydanticUndefined or field_info.default_factory is not None
        if has_default:
            continue
        data[field_name] = _synthesize_value(field_info.annotation, field_name, is_arabic, depth)
    return data


class _AsyncMixin:
    async def complete_async(self, prompt: str, system: str = "") -> str:
        if hasattr(self, "acomplete_with_meta"):
            resp = await self.acomplete_with_meta(prompt, system=system)  # type: ignore[attr-defined]
            return resp.text
        return await asyncio.to_thread(self.complete, prompt, system)  # type: ignore[attr-defined]


class LLMProvider(_AsyncMixin):
    """Base provider implementing telemetry, structured JSON repair, and fallback chains."""

    name: str = "base"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or Settings()
        self._model: str = self._settings.model_name
        self._timeout: float = float(getattr(self._settings, "llm_timeout_seconds", 30.0))
        self._max_retries: int = int(getattr(self._settings, "llm_max_retries", 2))
        self._max_tokens: int = int(getattr(self._settings, "llm_max_tokens", 4096))
        self._temperature: float = float(getattr(self._settings, "llm_temperature", 0.7))
        self._fallback_provider: str = str(getattr(self._settings, "llm_fallback_provider", "mock")).strip().lower()
        self._retry_base_delay: float = 0.5

    @property
    def model(self) -> str:
        return self._model

    def complete(self, prompt: str, system: str = "") -> str:
        return self.complete_with_meta(prompt, system=system).text

    def complete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        raise NotImplementedError

    async def acomplete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        return await asyncio.to_thread(
            self.complete_with_meta,
            prompt,
            system,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )

    def _resolve_structured_fallback_sync(
        self,
        prompt: str,
        schema: type[T],
        system: str,
        *,
        fallback_fn: Callable[[], T] | None,
        accumulated_usage: LLMUsage | None,
        last_error: Exception,
    ) -> tuple[T, LLMUsage]:
        fb_name = (self._fallback_provider or "").strip().lower()
        if fb_name == "none":
            raise last_error

        base_usage = accumulated_usage or LLMUsage(attempts=1, provider=self.name, model=self._model)

        if fb_name in ("anthropic", "openai", "ollama") and fb_name != self.name:
            try:
                fb_settings = replace(
                    self._settings,
                    llm_provider=fb_name,
                    llm_fallback_provider="none",
                )
                secondary = get_llm_provider(fb_settings)
                result, fb_usage = secondary.complete_structured(
                    prompt,
                    schema,
                    system=system,
                    fallback_fn=None,
                    max_repair_attempts=1,
                )
                merged = base_usage.merge(fb_usage)
                merged.fallback_used = True
                note = (
                    f"Primary provider '{self.name}' failed "
                    f"({type(last_error).__name__}: {last_error}); used fallback provider '{fb_name}'"
                )
                merged.warning = f"{merged.warning}; {note}" if merged.warning else note
                return result, merged
            except Exception as secondary_exc:
                last_error = secondary_exc

        if fallback_fn is not None:
            t0 = time.perf_counter()
            result = fallback_fn()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            warning = (
                f"Primary provider '{self.name}' failed "
                f"({type(last_error).__name__}: {last_error}); used fallback_fn"
            )
            fb_usage = LLMUsage(
                latency_ms=elapsed_ms,
                attempts=0,
                fallback_used=True,
                provider="",
                model="",
                warning=warning,
            )
            return result, base_usage.merge(fb_usage)

        if fb_name in ("mock", "", "dry-run", "dry_run"):
            mock_provider = SmartMockLLM(self._settings)
            result, mock_usage = mock_provider.complete_structured(
                prompt,
                schema,
                system=system,
                fallback_fn=None,
            )
            mock_usage.attempts = 0
            mock_usage.fallback_used = True
            mock_usage.warning = (
                f"Primary provider '{self.name}' failed "
                f"({type(last_error).__name__}: {last_error}); used mock fallback"
            )
            return result, base_usage.merge(mock_usage)

        raise last_error

    async def _resolve_structured_fallback_async(
        self,
        prompt: str,
        schema: type[T],
        system: str,
        *,
        fallback_fn: Callable[[], T] | None,
        accumulated_usage: LLMUsage | None,
        last_error: Exception,
    ) -> tuple[T, LLMUsage]:
        fb_name = (self._fallback_provider or "").strip().lower()
        if fb_name == "none":
            raise last_error

        base_usage = accumulated_usage or LLMUsage(attempts=1, provider=self.name, model=self._model)

        if fb_name in ("anthropic", "openai", "ollama") and fb_name != self.name:
            try:
                fb_settings = replace(
                    self._settings,
                    llm_provider=fb_name,
                    llm_fallback_provider="none",
                )
                secondary = get_llm_provider(fb_settings)
                result, fb_usage = await secondary.acomplete_structured(
                    prompt,
                    schema,
                    system=system,
                    fallback_fn=None,
                    max_repair_attempts=1,
                )
                merged = base_usage.merge(fb_usage)
                merged.fallback_used = True
                note = (
                    f"Primary provider '{self.name}' failed "
                    f"({type(last_error).__name__}: {last_error}); used fallback provider '{fb_name}'"
                )
                merged.warning = f"{merged.warning}; {note}" if merged.warning else note
                return result, merged
            except Exception as secondary_exc:
                last_error = secondary_exc

        if fallback_fn is not None:
            t0 = time.perf_counter()
            result = fallback_fn()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            warning = (
                f"Primary provider '{self.name}' failed "
                f"({type(last_error).__name__}: {last_error}); used fallback_fn"
            )
            fb_usage = LLMUsage(
                latency_ms=elapsed_ms,
                attempts=0,
                fallback_used=True,
                provider="",
                model="",
                warning=warning,
            )
            return result, base_usage.merge(fb_usage)

        if fb_name in ("mock", "", "dry-run", "dry_run"):
            mock_provider = SmartMockLLM(self._settings)
            result, mock_usage = await mock_provider.acomplete_structured(
                prompt,
                schema,
                system=system,
                fallback_fn=None,
            )
            mock_usage.attempts = 0
            mock_usage.fallback_used = True
            mock_usage.warning = (
                f"Primary provider '{self.name}' failed "
                f"({type(last_error).__name__}: {last_error}); used mock fallback"
            )
            return result, base_usage.merge(mock_usage)

        raise last_error

    def complete_structured(
        self,
        prompt: str,
        schema: type[T],
        system: str = "",
        *,
        fallback_fn: Callable[[], T] | None = None,
        max_repair_attempts: int = 2,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[T, LLMUsage]:
        structured_system = _build_structured_system(system, schema)
        current_prompt = prompt
        accumulated_usage: LLMUsage | None = None
        last_error: Exception = RuntimeError("Structured completion failed")
        total_passes = max(0, max_repair_attempts) + 1

        for pass_idx in range(total_passes):
            try:
                resp = self.complete_with_meta(
                    current_prompt,
                    system=structured_system,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=True,
                )
            except Exception as exc:
                last_error = exc
                break

            accumulated_usage = resp.usage if accumulated_usage is None else accumulated_usage.merge(resp.usage)

            try:
                payload = extract_json_payload(resp.text)
                validated = schema.model_validate(payload)
                return validated, accumulated_usage
            except (json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
                last_error = exc
                if pass_idx < total_passes - 1:
                    current_prompt = _build_repair_prompt(prompt, resp.text, exc)

        return self._resolve_structured_fallback_sync(
            prompt,
            schema,
            system,
            fallback_fn=fallback_fn,
            accumulated_usage=accumulated_usage,
            last_error=last_error,
        )

    async def acomplete_structured(
        self,
        prompt: str,
        schema: type[T],
        system: str = "",
        *,
        fallback_fn: Callable[[], T] | None = None,
        max_repair_attempts: int = 2,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[T, LLMUsage]:
        structured_system = _build_structured_system(system, schema)
        current_prompt = prompt
        accumulated_usage: LLMUsage | None = None
        last_error: Exception = RuntimeError("Structured completion failed")
        total_passes = max(0, max_repair_attempts) + 1

        for pass_idx in range(total_passes):
            try:
                resp = await self.acomplete_with_meta(
                    current_prompt,
                    system=structured_system,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=True,
                )
            except Exception as exc:
                last_error = exc
                break

            accumulated_usage = resp.usage if accumulated_usage is None else accumulated_usage.merge(resp.usage)

            try:
                payload = extract_json_payload(resp.text)
                validated = schema.model_validate(payload)
                return validated, accumulated_usage
            except (json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
                last_error = exc
                if pass_idx < total_passes - 1:
                    current_prompt = _build_repair_prompt(prompt, resp.text, exc)

        return await self._resolve_structured_fallback_async(
            prompt,
            schema,
            system,
            fallback_fn=fallback_fn,
            accumulated_usage=accumulated_usage,
            last_error=last_error,
        )


class SmartMockLLM(LLMProvider):
    """Deterministic, context-aware offline provider used for tests and zero-key runs."""

    name = "mock"

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__(settings or Settings())
        self._model = "smart-mock-v2"

    @staticmethod
    def _detect_task(prompt: str, system: str) -> str:
        combined = f"{system} {prompt}".lower()
        if any(k in combined for k in ("critic", "audit", "compliance", "policy")):
            return "audit"
        if any(k in combined for k in ("optimize", "roas", "ctr", "metrics")):
            return "optimize"
        if any(k in combined for k in ("strategy", "persona", "funnel", "hypothesis")):
            return "strategy"
        if any(k in combined for k in ("creative", "headline", "variant", "ad copy")):
            return "creative"
        if any(k in combined for k in ("summary", "summarise", "summarize")):
            return "summary"
        return "campaign"

    def complete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        t0 = time.perf_counter()
        is_arabic = bool(_ARABIC_RE.search(prompt))
        task = self._detect_task(prompt, system)
        lang = "ar" if is_arabic else "en"

        if json_mode:
            payload = {
                "provider": "mock",
                "model": self._model,
                "language": lang,
                "task": task,
                "summary": (
                    f"[mock] مسودة حتمية بدون مفتاح API لمهمة {task}."
                    if is_arabic
                    else f"[mock] Deterministic offline draft for {task} task."
                ),
            }
            text = json.dumps(payload, ensure_ascii=False)
        elif is_arabic:
            text = (
                f"[mock] تم إنشاء مسودة {task} حتمية دون اتصال بالإنترنت أو مفتاح API. "
                "يمكنك ضبط LLM_PROVIDER=anthropic أو openai أو ollama لتوليد نصوص حية."
            )
        else:
            text = (
                f"[mock] Deterministic offline {task} draft generated without live API credits. "
                "The plan, tool results, and bilingual assets were produced locally. "
                "Configure LLM_PROVIDER=anthropic, openai, or ollama for model-written copy."
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        usage = LLMUsage(
            input_tokens=_approx_tokens(f"{system}\n{prompt}"),
            output_tokens=_approx_tokens(text),
            latency_ms=round(elapsed_ms, 2),
            estimated_cost_usd=0.0,
            attempts=1,
            fallback_used=False,
            provider=self.name,
            model=self._model,
        )
        return LLMResponse(text=text, usage=usage)

    async def acomplete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        return self.complete_with_meta(
            prompt,
            system=system,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )

    def complete_structured(
        self,
        prompt: str,
        schema: type[T],
        system: str = "",
        *,
        fallback_fn: Callable[[], T] | None = None,
        max_repair_attempts: int = 2,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[T, LLMUsage]:
        t0 = time.perf_counter()
        if fallback_fn is not None:
            result = fallback_fn()
        else:
            is_arabic = bool(_ARABIC_RE.search(prompt))
            synthesized = _synthesize_schema_dict(schema, is_arabic=is_arabic)
            result = schema.model_validate(synthesized)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        serialized = result.model_dump_json() if isinstance(result, BaseModel) else str(result)
        usage = LLMUsage(
            input_tokens=_approx_tokens(f"{system}\n{prompt}"),
            output_tokens=_approx_tokens(serialized),
            latency_ms=round(elapsed_ms, 2),
            estimated_cost_usd=0.0,
            attempts=1,
            fallback_used=False,
            provider=self.name,
            model=self._model,
        )
        return result, usage

    async def acomplete_structured(
        self,
        prompt: str,
        schema: type[T],
        system: str = "",
        *,
        fallback_fn: Callable[[], T] | None = None,
        max_repair_attempts: int = 2,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[T, LLMUsage]:
        return self.complete_structured(
            prompt,
            schema,
            system=system,
            fallback_fn=fallback_fn,
            max_repair_attempts=max_repair_attempts,
            temperature=temperature,
            max_tokens=max_tokens,
        )


# Backward-compatible alias preserved for existing callers and tests.
MockLLM = SmartMockLLM


class _OpenAICompatibleLLM(LLMProvider):
    """Shared base for OpenAI-compatible Chat Completions providers (OpenAI & Ollama)."""

    def __init__(
        self,
        settings: Settings,
        *,
        api_key: str,
        base_url: str | None,
        model: str,
    ) -> None:
        super().__init__(settings)
        from openai import OpenAI  # lazy import (INV-1)

        self._api_key = api_key
        self._base_url = base_url
        self._model = model
        client_kwargs: dict[str, Any] = {
            "api_key": api_key,
            "timeout": self._timeout,
            "max_retries": 0,
        }
        if base_url:
            client_kwargs["base_url"] = base_url
        self._client = OpenAI(**client_kwargs)
        self._async_client: Any = None

    def _get_async_client(self) -> Any:
        if self._async_client is None:
            from openai import AsyncOpenAI  # lazy import (INV-1)

            client_kwargs: dict[str, Any] = {
                "api_key": self._api_key,
                "timeout": self._timeout,
                "max_retries": 0,
            }
            if self._base_url:
                client_kwargs["base_url"] = self._base_url
            self._async_client = AsyncOpenAI(**client_kwargs)
        return self._async_client

    def _build_kwargs(
        self,
        prompt: str,
        system: str,
        *,
        temperature: float | None,
        max_tokens: int | None,
        json_mode: bool,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system or DEFAULT_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": self._temperature if temperature is None else temperature,
            "max_tokens": self._max_tokens if max_tokens is None else max_tokens,
            "timeout": self._timeout,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        return kwargs

    def _parse_response(self, response: Any, *, latency_ms: float, attempts: int) -> LLMResponse:
        choices = getattr(response, "choices", None)
        if not choices:
            raise RuntimeError(f"{self.name} returned empty choices for model {self._model!r}")
        message = getattr(choices[0], "message", None)
        text = getattr(message, "content", None) or ""
        raw_usage = getattr(response, "usage", None)
        in_tok = int(getattr(raw_usage, "prompt_tokens", 0) or 0)
        out_tok = int(getattr(raw_usage, "completion_tokens", 0) or 0)
        usage = LLMUsage(
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=round(latency_ms, 2),
            estimated_cost_usd=estimate_cost_usd(self._model, in_tok, out_tok, provider=self.name),
            attempts=attempts,
            fallback_used=False,
            provider=self.name,
            model=self._model,
        )
        return LLMResponse(text=text, usage=usage)

    def complete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        kwargs = self._build_kwargs(
            prompt,
            system,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )
        t0 = time.perf_counter()
        response, attempts = _retry_sync(
            lambda: self._client.chat.completions.create(**kwargs),
            max_retries=self._max_retries,
            base_delay=self._retry_base_delay,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return self._parse_response(response, latency_ms=elapsed_ms, attempts=attempts)

    async def acomplete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        kwargs = self._build_kwargs(
            prompt,
            system,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )
        client = self._get_async_client()
        t0 = time.perf_counter()
        response, attempts = await _retry_async(
            lambda: client.chat.completions.create(**kwargs),
            max_retries=self._max_retries,
            base_delay=self._retry_base_delay,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return self._parse_response(response, latency_ms=elapsed_ms, attempts=attempts)


class OpenAILLM(_OpenAICompatibleLLM):
    """OpenAI and Codex-compatible endpoints (optional OPENAI_BASE_URL)."""

    name = "openai"

    def __init__(self, settings: Settings) -> None:
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required for LLM_PROVIDER=openai")
        super().__init__(
            settings,
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url or None,
            model=settings.model_name or "gpt-4o-mini",
        )


class OllamaLLM(_OpenAICompatibleLLM):
    """Local Ollama server via its OpenAI-compatible endpoint."""

    name = "ollama"

    def __init__(self, settings: Settings) -> None:
        super().__init__(
            settings,
            api_key="ollama",
            base_url=settings.ollama_base_url,
            model=settings.ollama_model or settings.model_name or "llama3.1",
        )


class AnthropicLLM(LLMProvider):
    """Anthropic Messages API provider with explicit timeout, retry, and telemetry."""

    name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for LLM_PROVIDER=anthropic")
        from anthropic import Anthropic  # lazy import (INV-1)

        self._api_key = settings.anthropic_api_key
        self._model = settings.model_name or "claude-3-5-sonnet-latest"
        self._client = Anthropic(
            api_key=self._api_key,
            timeout=self._timeout,
            max_retries=0,
        )
        self._async_client: Any = None

    def _get_async_client(self) -> Any:
        if self._async_client is None:
            from anthropic import AsyncAnthropic  # lazy import (INV-1)

            self._async_client = AsyncAnthropic(
                api_key=self._api_key,
                timeout=self._timeout,
                max_retries=0,
            )
        return self._async_client

    def _build_kwargs(
        self,
        prompt: str,
        system: str,
        *,
        temperature: float | None,
        max_tokens: int | None,
        json_mode: bool,
    ) -> dict[str, Any]:
        sys_prompt = (system or DEFAULT_SYSTEM_PROMPT).strip()
        if json_mode and "json" not in sys_prompt.lower():
            sys_prompt = (
                f"{sys_prompt}\n"
                "Respond with ONLY a single valid JSON object and no markdown or commentary."
            )
        return {
            "model": self._model,
            "max_tokens": self._max_tokens if max_tokens is None else max_tokens,
            "temperature": self._temperature if temperature is None else temperature,
            "system": sys_prompt,
            "messages": [{"role": "user", "content": prompt}],
            "timeout": self._timeout,
        }

    def _parse_response(self, message: Any, *, latency_ms: float, attempts: int) -> LLMResponse:
        blocks = getattr(message, "content", None) or []
        text = "".join(
            getattr(block, "text", "") for block in blocks if getattr(block, "type", "") == "text"
        )
        raw_usage = getattr(message, "usage", None)
        in_tok = int(getattr(raw_usage, "input_tokens", 0) or 0)
        out_tok = int(getattr(raw_usage, "output_tokens", 0) or 0)
        usage = LLMUsage(
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=round(latency_ms, 2),
            estimated_cost_usd=estimate_cost_usd(self._model, in_tok, out_tok, provider=self.name),
            attempts=attempts,
            fallback_used=False,
            provider=self.name,
            model=self._model,
        )
        return LLMResponse(text=text, usage=usage)

    def complete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        kwargs = self._build_kwargs(
            prompt,
            system,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )
        t0 = time.perf_counter()
        message, attempts = _retry_sync(
            lambda: self._client.messages.create(**kwargs),
            max_retries=self._max_retries,
            base_delay=self._retry_base_delay,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return self._parse_response(message, latency_ms=elapsed_ms, attempts=attempts)

    async def acomplete_with_meta(
        self,
        prompt: str,
        system: str = "",
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        kwargs = self._build_kwargs(
            prompt,
            system,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )
        client = self._get_async_client()
        t0 = time.perf_counter()
        message, attempts = await _retry_async(
            lambda: client.messages.create(**kwargs),
            max_retries=self._max_retries,
            base_delay=self._retry_base_delay,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return self._parse_response(message, latency_ms=elapsed_ms, attempts=attempts)


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    settings = settings or Settings.from_env()
    provider = (settings.llm_provider or "mock").strip().lower()
    if provider == "anthropic":
        return AnthropicLLM(settings)
    if provider == "openai":
        return OpenAILLM(settings)
    if provider == "ollama":
        return OllamaLLM(settings)
    if provider in ("mock", "", "dry-run", "dry_run"):
        return SmartMockLLM(settings)
    raise ValueError(f"Unknown LLM_PROVIDER: {provider!r} (use mock|anthropic|openai|ollama)")
