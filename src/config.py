"""Runtime configuration loaded from environment variables / .env."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:  # optional at import time; declared as a dependency
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass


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

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            llm_provider=(os.getenv("LLM_PROVIDER") or os.getenv("ADFORGE_PROVIDER") or "mock").strip().lower(),
            model_name=os.getenv("MODEL_NAME", "").strip(),
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
            openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
            openai_base_url=os.getenv("OPENAI_BASE_URL", "").strip(),
            ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").strip(),
            ollama_model=os.getenv("OLLAMA_MODEL", "").strip(),
            brand_memory_db=os.getenv("BRAND_MEMORY_DB", "data/brand_memory.db"),
            outputs_dir=os.getenv("OUTPUTS_DIR", "outputs"),
            host=os.getenv("HOST", "127.0.0.1"),
            port=int(os.getenv("PORT", "8000")),
        )

    @property
    def db_path(self) -> Path:
        return Path(self.brand_memory_db)

    @property
    def outputs_path(self) -> Path:
        return Path(self.outputs_dir)
