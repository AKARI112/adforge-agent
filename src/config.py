"""Runtime configuration loaded from environment variables / .env."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

try:  # optional at import time; declared as a dependency
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

DEFAULT_CORS_ORIGINS: tuple[str, ...] = ("http://localhost:8000", "http://127.0.0.1:8000")


def _env_str(*names: str, default: str = "") -> str:
    """Return the first non-empty stripped environment variable among ``names``."""
    for name in names:
        raw = os.getenv(name)
        if raw is not None:
            cleaned = raw.strip()
            if cleaned:
                return cleaned
    return default


def _env_int(
    name: str,
    default: int,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    cleaned = raw.strip()
    try:
        value = int(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid {name}: {raw!r} (expected integer)") from exc
    if min_value is not None and value < min_value:
        bound = f"{min_value}..{max_value}" if max_value is not None else f">= {min_value}"
        raise ValueError(f"Invalid {name}: {value} (expected {bound})")
    if max_value is not None and value > max_value:
        bound = f"{min_value}..{max_value}" if min_value is not None else f"<= {max_value}"
        raise ValueError(f"Invalid {name}: {value} (expected {bound})")
    return value


def _env_float(
    name: str,
    default: float,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    exclusive_min: float | None = None,
) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    cleaned = raw.strip()
    try:
        value = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid {name}: {raw!r} (expected number)") from exc
    if not math.isfinite(value):
        raise ValueError(f"Invalid {name}: {raw!r} (expected finite number)")
    if value == 0.0:
        value = 0.0
    if exclusive_min is not None and value <= exclusive_min:
        raise ValueError(f"Invalid {name}: {value} (expected > {exclusive_min})")
    if min_value is not None and value < min_value:
        bound = f"{min_value}..{max_value}" if max_value is not None else f">= {min_value}"
        raise ValueError(f"Invalid {name}: {value} (expected {bound})")
    if max_value is not None and value > max_value:
        bound = f"{min_value}..{max_value}" if min_value is not None else f"<= {max_value}"
        raise ValueError(f"Invalid {name}: {value} (expected {bound})")
    return value


def _env_origins(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    origins = tuple(part.strip() for part in raw.split(",") if part.strip())
    return origins or default


@dataclass(frozen=True)
class Settings:
    llm_provider: str = "mock"  # mock | anthropic | openai | ollama
    model_name: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = ""
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = ""
    brand_memory_db: str = "data/brand_memory.db"
    outputs_dir: str = "outputs"
    host: str = "127.0.0.1"
    port: int = 8000
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_fallback_provider: str = "mock"
    llm_max_tokens: int = 4096
    llm_temperature: float = 0.7
    critic_pass_threshold: int = 85
    api_key: str = ""
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    max_upload_bytes: int = 2_097_152

    def __post_init__(self) -> None:
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not (1 <= self.port <= 65535):
            raise ValueError(f"Invalid port: {self.port!r} (expected 1..65535)")
        if (
            isinstance(self.llm_timeout_seconds, bool)
            or not isinstance(self.llm_timeout_seconds, (int, float))
            or not math.isfinite(self.llm_timeout_seconds)
            or self.llm_timeout_seconds <= 0.0
        ):
            raise ValueError(
                f"Invalid llm_timeout_seconds: {self.llm_timeout_seconds!r} (expected finite float > 0)"
            )
        if (
            isinstance(self.llm_max_retries, bool)
            or not isinstance(self.llm_max_retries, int)
            or not (0 <= self.llm_max_retries <= 10)
        ):
            raise ValueError(f"Invalid llm_max_retries: {self.llm_max_retries!r} (expected 0..10)")
        if (
            isinstance(self.llm_max_tokens, bool)
            or not isinstance(self.llm_max_tokens, int)
            or not (1 <= self.llm_max_tokens <= 200_000)
        ):
            raise ValueError(f"Invalid llm_max_tokens: {self.llm_max_tokens!r} (expected 1..200000)")
        if (
            isinstance(self.llm_temperature, bool)
            or not isinstance(self.llm_temperature, (int, float))
            or not math.isfinite(self.llm_temperature)
            or not (0.0 <= self.llm_temperature <= 2.0)
        ):
            raise ValueError(
                f"Invalid llm_temperature: {self.llm_temperature!r} (expected finite float 0.0..2.0)"
            )
        if (
            isinstance(self.critic_pass_threshold, bool)
            or not isinstance(self.critic_pass_threshold, int)
            or not (0 <= self.critic_pass_threshold <= 100)
        ):
            raise ValueError(
                f"Invalid critic_pass_threshold: {self.critic_pass_threshold!r} (expected 0..100)"
            )
        if (
            isinstance(self.max_upload_bytes, bool)
            or not isinstance(self.max_upload_bytes, int)
            or self.max_upload_bytes < 1
        ):
            raise ValueError(f"Invalid max_upload_bytes: {self.max_upload_bytes!r} (expected >= 1)")
        if not isinstance(self.cors_origins, tuple) or not all(
            isinstance(origin, str) for origin in self.cors_origins
        ):
            raise ValueError(
                f"Invalid cors_origins: {self.cors_origins!r} (expected tuple[str, ...])"
            )

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            llm_provider=_env_str("LLM_PROVIDER", "ADFORGE_PROVIDER", default="mock").lower(),
            model_name=_env_str("MODEL_NAME", default=""),
            anthropic_api_key=_env_str("ANTHROPIC_API_KEY", default=""),
            openai_api_key=_env_str("OPENAI_API_KEY", default=""),
            openai_base_url=_env_str("OPENAI_BASE_URL", default=""),
            ollama_base_url=_env_str("OLLAMA_BASE_URL", default="http://localhost:11434/v1"),
            ollama_model=_env_str("OLLAMA_MODEL", default=""),
            brand_memory_db=_env_str("BRAND_MEMORY_DB", "ADFORGE_DB_PATH", default="data/brand_memory.db"),
            outputs_dir=_env_str("OUTPUTS_DIR", default="outputs"),
            host=_env_str("HOST", default="127.0.0.1"),
            port=_env_int("PORT", 8000, min_value=1, max_value=65535),
            llm_timeout_seconds=_env_float("LLM_TIMEOUT_SECONDS", 30.0, exclusive_min=0.0),
            llm_max_retries=_env_int("LLM_MAX_RETRIES", 2, min_value=0, max_value=10),
            llm_fallback_provider=_env_str("LLM_FALLBACK_PROVIDER", default="mock").lower(),
            llm_max_tokens=_env_int("LLM_MAX_TOKENS", 4096, min_value=1, max_value=200_000),
            llm_temperature=_env_float("LLM_TEMPERATURE", 0.7, min_value=0.0, max_value=2.0),
            critic_pass_threshold=_env_int("CRITIC_PASS_THRESHOLD", 85, min_value=0, max_value=100),
            api_key=_env_str("ADFORGE_API_KEY", default=""),
            cors_origins=_env_origins("CORS_ORIGINS", default=DEFAULT_CORS_ORIGINS),
            max_upload_bytes=_env_int("MAX_UPLOAD_BYTES", 2_097_152, min_value=1),
        )

    @property
    def db_path(self) -> Path:
        return Path(self.brand_memory_db)

    @property
    def outputs_path(self) -> Path:
        return Path(self.outputs_dir)
