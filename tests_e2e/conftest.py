"""Collection-safe, strictly isolated E2E test harness for AdForge Agent."""

from __future__ import annotations

import contextlib
import csv
import io
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tests_e2e.helpers import (
    EXAMPLES_DIR,
    REPO_ROOT,
    SRC_DIR,
    import_public,
    inspect_create_app_kwargs,
    require_attr,
)

for _p in (str(REPO_ROOT), str(SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_CLEARED_ENV_VARS: tuple[str, ...] = (
    "ADFORGE_PROVIDER",
    "MODEL_NAME",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OLLAMA_BASE_URL",
    "OLLAMA_MODEL",
    "CORS_ORIGINS",
    "MAX_UPLOAD_BYTES",
    "CRITIC_PASS_THRESHOLD",
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_RETRIES",
    "LLM_FALLBACK_PROVIDER",
    "LLM_MAX_TOKENS",
    "LLM_TEMPERATURE",
    "HOST",
    "PORT",
)


def pytest_configure(config: pytest.Config) -> None:
    """Register E2E tier markers cleanly."""
    config.addinivalue_line("markers", "tier1: Tier 1 isolated happy-path feature contract tests")
    config.addinivalue_line("markers", "tier2: Tier 2 boundary, edge, Arabic and security tests")
    config.addinivalue_line("markers", "tier3: Tier 3 cross-feature pairwise combination tests")
    config.addinivalue_line("markers", "tier4: Tier 4 multi-step real-world E2E scenarios")


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Guarantee strict DB, output, and offline mock isolation for every test."""
    db_file = tmp_path / "adforge_e2e.db"
    out_dir = tmp_path / "outputs"
    exp_dir = tmp_path / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    exp_dir.mkdir(parents=True, exist_ok=True)

    for var in _CLEARED_ENV_VARS:
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("ADFORGE_API_KEY", "")
    monkeypatch.setenv("BRAND_MEMORY_DB", str(db_file))
    monkeypatch.setenv("ADFORGE_DB_PATH", str(db_file))
    monkeypatch.setenv("OUTPUTS_DIR", str(out_dir))

    return {
        "tmp_path": tmp_path,
        "db_path": db_file,
        "outputs_dir": out_dir,
        "exports_dir": exp_dir,
    }


@pytest.fixture
def db_path(isolated_env: dict[str, Path]) -> Path:
    return isolated_env["db_path"]


@pytest.fixture
def outputs_dir(isolated_env: dict[str, Path]) -> Path:
    return isolated_env["outputs_dir"]


@pytest.fixture
def exports_dir(isolated_env: dict[str, Path]) -> Path:
    return isolated_env["exports_dir"]


@pytest.fixture
def make_client(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., TestClient]:
    """Factory creating isolated FastAPI TestClient instances with clean lifespan teardown."""
    stack = contextlib.ExitStack()

    def _factory(
        *,
        api_key: str = "",
        cors_origins: str | None = None,
        max_upload_bytes: int | None = None,
        db_override: Path | None = None,
        output_override: Path | None = None,
        env_overrides: dict[str, str | None] | None = None,
        raise_server_exceptions: bool = False,
        pass_explicit_paths: bool = True,
    ) -> TestClient:
        monkeypatch.setenv("ADFORGE_API_KEY", api_key)
        if cors_origins is not None:
            monkeypatch.setenv("CORS_ORIGINS", cors_origins)
        if max_upload_bytes is not None:
            monkeypatch.setenv("MAX_UPLOAD_BYTES", str(max_upload_bytes))

        target_db = db_override or isolated_env["db_path"]
        target_out = output_override or isolated_env["outputs_dir"]
        if pass_explicit_paths:
            monkeypatch.setenv("BRAND_MEMORY_DB", str(target_db))
            monkeypatch.setenv("ADFORGE_DB_PATH", str(target_db))
            monkeypatch.setenv("OUTPUTS_DIR", str(target_out))

        if env_overrides:
            for key, val in env_overrides.items():
                if val is None:
                    monkeypatch.delenv(key, raising=False)
                else:
                    monkeypatch.setenv(key, val)

        settings_cls = require_attr("config", "Settings")
        create_app = require_attr("web.app", "create_app")
        settings = settings_cls.from_env()

        if pass_explicit_paths:
            kwargs = inspect_create_app_kwargs(create_app, settings, target_db, target_out)
        else:
            kwargs = inspect_create_app_kwargs(create_app, settings, Path(settings.brand_memory_db), target_out)
            kwargs.pop("db_path", None)

        app = create_app(**kwargs)
        return stack.enter_context(TestClient(app, raise_server_exceptions=raise_server_exceptions))

    yield _factory
    stack.close()


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()


@pytest.fixture
def cli_invoke(isolated_env: dict[str, Path]) -> Callable[..., Any]:
    """Invoke Typer CLI commands cleanly against isolated DB and outputs."""
    runner = CliRunner()

    def _invoke(
        args: list[str],
        *,
        env: dict[str, str] | None = None,
        input_text: str | None = None,
    ) -> Any:
        cli_app = require_attr("cli", "app")
        merged_env: dict[str, str] = {
            "LLM_PROVIDER": "mock",
            "ADFORGE_API_KEY": "",
            "BRAND_MEMORY_DB": str(isolated_env["db_path"]),
            "ADFORGE_DB_PATH": str(isolated_env["db_path"]),
            "OUTPUTS_DIR": str(isolated_env["outputs_dir"]),
        }
        if env:
            for k, v in env.items():
                if v is None:
                    merged_env.pop(k, None)
                else:
                    merged_env[k] = v
        return runner.invoke(cli_app, args, env=merged_env, input=input_text)

    return _invoke


@pytest.fixture
def mcp_module(isolated_env: dict[str, Path]) -> ModuleType:
    """Lazily import mcp_server inside isolated env."""
    return import_public("mcp_server")


@pytest.fixture
def mcp_call(mcp_module: ModuleType) -> Callable[..., Any]:
    def _call(tool_name: str, **kwargs: Any) -> Any:
        fn = require_attr("mcp_server", tool_name)
        return fn(**kwargs)

    return _call


@pytest.fixture
def brand_kit_factory() -> Callable[..., Any]:
    def _build(**overrides: Any) -> Any:
        brand_cls = require_attr("models.schemas", "BrandKit")
        data: dict[str, Any] = {
            "brand_name": "Studio Test Store | متجر اختبار الاستوديو",
            "tone": "warm, confident, and practical",
            "target_audience": "GCC and global online shoppers aged 24-40",
            "forbidden_claims": ["cheap", "miracle", "رخيص", "معجزة"],
            "primary_color": "#0F172A",
            "secondary_color": "#F59E0B",
            "accent_color": "#38BDF8",
            "languages": "bilingual",
            "target_markets": ["SA", "AE", "US"],
        }
        data.update(overrides)
        return brand_cls(**data)

    return _build


@pytest.fixture
def product_brief_factory() -> Callable[..., Any]:
    def _build(**overrides: Any) -> Any:
        brief_cls = require_attr("models.schemas", "ProductBrief")
        data: dict[str, Any] = {
            "product_name": "Smart Desk Lamp | مصباح مكتب ذكي",
            "description": "Eye-care LED desk lamp with integrated 15W wireless charging pad and touch dimmer.",
            "price": 149.0,
            "currency": "SAR",
            "unique_selling_points": [
                "Flicker-free eye-care LED",
                "Built-in 15W wireless charger",
            ],
            "offer": "20% off first order",
            "discount_percent": 20,
            "landing_page_url": "https://example.com/smart-desk-lamp",
            "objective": "conversions",
            "monthly_budget": 3000.0,
        }
        data.update(overrides)
        return brief_cls(**data)

    return _build


@pytest.fixture
def arabic_brand_kit(brand_kit_factory: Callable[..., Any]) -> Any:
    return brand_kit_factory(
        brand_name="متجر اختبار الإضاءة",
        tone="ودودة وواثقة وعصرية",
        target_audience="المتسوقون عبر الإنترنت في السعودية والخليج",
        forbidden_claims=["رخيص", "معجزة", "نتائج مضمونة"],
        languages="ar",
        target_markets=["SA", "AE"],
    )


@pytest.fixture
def arabic_product_brief(product_brief_factory: Callable[..., Any]) -> Any:
    return product_brief_factory(
        product_name="مصباح مكتب ذكي",
        description="إضاءة مريحة للعين مع شاحن لاسلكي مدمج وتحكم باللمس",
        price=189.0,
        currency="SAR",
        unique_selling_points=["إضاءة مريحة للعين", "شحن لاسلكي سريع"],
        offer="خصم 15% لأول طلب",
        discount_percent=15,
        landing_page_url="https://example.com/ar/smart-lamp",
        objective="conversions",
        monthly_budget=3000.0,
    )


@pytest.fixture
def metrics_csv_builder() -> Callable[..., str]:
    def _build(
        rows: list[dict[str, Any]] | None = None,
        *,
        bom: bool = False,
        header_style: str = "standard",
    ) -> str:
        default_rows: list[dict[str, Any]] = [
            {
                "variant_id": "meta_feed-en-1",
                "platform": "meta_feed",
                "impressions": 20000,
                "clicks": 600,
                "spend": 300,
                "conversions": 60,
                "revenue": 1800,
            },
            {
                "variant_id": "tiktok-ar-2",
                "platform": "tiktok",
                "impressions": 25000,
                "clicks": 150,
                "spend": 250,
                "conversions": 8,
                "revenue": 220,
            },
            {
                "variant_id": "google_search-en-3",
                "platform": "google_search",
                "impressions": 6000,
                "clicks": 240,
                "spend": 320,
                "conversions": 20,
                "revenue": 720,
            },
            {
                "variant_id": "snapchat-ar-4",
                "platform": "snapchat",
                "impressions": 120,
                "clicks": 4,
                "spend": 12,
                "conversions": 1,
                "revenue": 90,
            },
        ]
        records = rows if rows is not None else default_rows
        if header_style == "meta_aliases":
            fieldnames = [
                "Ad Name",
                "Platform",
                "Impressions",
                "Link Clicks",
                "Amount Spent",
                "Purchases",
                "Purchase Conversion Value",
            ]
            key_map = {
                "Ad Name": "variant_id",
                "Platform": "platform",
                "Impressions": "impressions",
                "Link Clicks": "clicks",
                "Amount Spent": "spend",
                "Purchases": "conversions",
                "Purchase Conversion Value": "revenue",
            }
        else:
            fieldnames = [
                "variant_id",
                "platform",
                "impressions",
                "clicks",
                "spend",
                "conversions",
                "revenue",
            ]
            key_map = {k: k for k in fieldnames}

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for record in records:
            writer.writerow({col: record[src_key] for col, src_key in key_map.items()})
        text = buf.getvalue()
        return f"\ufeff{text}" if bom else text

    return _build


@pytest.fixture(scope="session")
def shipped_fixtures() -> dict[str, Any]:
    sample_metrics_path = EXAMPLES_DIR / "sample_metrics.csv"
    return {
        "root_brand_kit_path": REPO_ROOT / "brand_kit_bilingual.json",
        "example_brand_kit_path": EXAMPLES_DIR / "brand_kit_bilingual.json",
        "brand_kit_path": EXAMPLES_DIR / "brand_kit_bilingual.json",
        "product_brief_path": EXAMPLES_DIR / "product_brief.json",
        "sample_metrics_path": sample_metrics_path,
        "sample_metrics_text": sample_metrics_path.read_text(encoding="utf-8"),
    }
