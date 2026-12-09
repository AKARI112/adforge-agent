"""Tier 1 E2E Tests: 58 isolated happy-path contract tests covering F01-F19 & INV-1-INV-7."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlparse

import pytest
from pydantic import BaseModel

from tests_e2e.helpers import (
    ALL_PLATFORMS,
    ALL_SVG_SIZES,
    ALL_SVG_TEMPLATES,
    REPO_ROOT,
    SRC_DIR,
    has_arabic,
    parse_cli_json,
    parse_sse_events,
    parse_svg_xml,
    require_attr,
    verify_zip_manifest,
)

pytestmark = pytest.mark.tier1


def _extract_funnel_pct(split: dict[str, Any], stage: str) -> float:
    val = split[stage]
    if isinstance(val, dict):
        return float(val.get("percent", val.get("pct", 0.0)))
    return float(val)


def _extract_platform_entries(split: Any) -> list[dict[str, Any]]:
    if isinstance(split, list):
        return [dict(item) for item in split]
    if isinstance(split, dict):
        entries: list[dict[str, Any]] = []
        for plat, val in split.items():
            if isinstance(val, dict):
                entry = dict(val)
                entry.setdefault("platform", plat)
                entries.append(entry)
        return entries
    raise AssertionError(f"Unsupported platform_budget_split shape: {type(split)!r}")


def _extract_resource_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, (bytes, bytearray)):
        return result.decode("utf-8")
    if isinstance(result, list):
        parts: list[str] = []
        for item in result:
            if isinstance(item, str):
                parts.append(item)
            elif hasattr(item, "content"):
                parts.append(str(item.content))
            elif hasattr(item, "text"):
                parts.append(str(item.text))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    if hasattr(result, "content"):
        return str(result.content)
    if hasattr(result, "text"):
        return str(result.text)
    return str(result)


# =============================================================================
# Group A: Config, Env Parity & LLM Mock Runtime (F01, F03) — 6 Tests
# =============================================================================


def test_t1_a01_settings_defaults_and_empty_port_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """F01: Settings.from_env() returns hardened defaults and safely falls back on empty PORT."""
    for var in ("BRAND_MEMORY_DB", "ADFORGE_DB_PATH", "LLM_PROVIDER", "ADFORGE_PROVIDER", "ADFORGE_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("PORT", "")

    settings_cls = require_attr("config", "Settings")
    s = settings_cls.from_env()

    assert s.llm_provider == "mock"
    assert s.brand_memory_db == "data/brand_memory.db"
    assert s.port == 8000
    assert s.llm_timeout_seconds == 30.0
    assert s.llm_max_retries == 2
    assert s.llm_fallback_provider == "mock"
    assert s.llm_max_tokens == 4096
    assert s.llm_temperature == 0.7
    assert s.critic_pass_threshold == 85
    assert s.api_key == ""
    assert s.max_upload_bytes == 2_097_152
    assert "http://localhost:8000" in s.cors_origins
    assert "http://127.0.0.1:8000" in s.cors_origins


def test_t1_a02_settings_db_path_provider_and_security_env_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F01: ADFORGE_DB_PATH alias, BRAND_MEMORY_DB precedence, ADFORGE_PROVIDER and security env vars."""
    settings_cls = require_attr("config", "Settings")
    alias_db = str(tmp_path / "alias.db")
    primary_db = str(tmp_path / "primary.db")

    # Case 1: Alias env vars only
    monkeypatch.delenv("BRAND_MEMORY_DB", raising=False)
    monkeypatch.setenv("ADFORGE_DB_PATH", alias_db)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("ADFORGE_PROVIDER", "mock")
    s1 = settings_cls.from_env()
    assert s1.brand_memory_db == alias_db
    assert s1.llm_provider == "mock"

    # Case 2: Primary BRAND_MEMORY_DB takes precedence + security controls
    monkeypatch.setenv("BRAND_MEMORY_DB", primary_db)
    monkeypatch.setenv("ADFORGE_DB_PATH", alias_db)
    monkeypatch.setenv("ADFORGE_API_KEY", "k123")
    monkeypatch.setenv("CORS_ORIGINS", "https://app.example.com,http://localhost:3000")
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "1048576")
    monkeypatch.setenv("CRITIC_PASS_THRESHOLD", "90")
    s2 = settings_cls.from_env()

    assert s2.brand_memory_db == primary_db
    assert s2.api_key == "k123"
    assert s2.max_upload_bytes == 1_048_576
    assert s2.critic_pass_threshold == 90
    assert "https://app.example.com" in s2.cors_origins
    assert "http://localhost:3000" in s2.cors_origins


def test_t1_a03_settings_runtime_llm_controls_and_custom_port(monkeypatch: pytest.MonkeyPatch) -> None:
    """F01: Runtime LLM controls and custom PORT parse accurately."""
    monkeypatch.setenv("PORT", "8088")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "45.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "4")
    monkeypatch.setenv("LLM_MAX_TOKENS", "2048")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.25")
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "none")

    settings_cls = require_attr("config", "Settings")
    s = settings_cls.from_env()

    assert s.port == 8088
    assert s.llm_timeout_seconds == 45.5
    assert s.llm_max_retries == 4
    assert s.llm_max_tokens == 2048
    assert s.llm_temperature == 0.25
    assert s.llm_fallback_provider == "none"


async def test_t1_a04_mock_llm_sync_async_complete_and_lazy_sdk_imports(tmp_path: Path) -> None:
    """F03/INV-1/INV-6: Mock LLM supports sync+async complete offline and never eagerly imports live SDKs."""
    get_llm_provider = require_attr("agent.llm", "get_llm_provider")
    llm = get_llm_provider()
    assert "mock" in llm.name.lower()

    prompt = "Generate ad hook for Smart Desk Lamp"
    out_sync = llm.complete(prompt)
    out_async = await llm.complete_async(prompt)

    assert isinstance(out_sync, str) and len(out_sync.strip()) > 0
    assert isinstance(out_async, str) and len(out_async.strip()) > 0
    assert "mock" in out_sync.lower()
    assert "mock" in out_async.lower()

    # Subprocess check confirming live SDKs are lazily imported
    env = {
        **os.environ,
        "PYTHONPATH": str(SRC_DIR),
        "LLM_PROVIDER": "mock",
        "ANTHROPIC_API_KEY": "",
        "OPENAI_API_KEY": "",
        "BRAND_MEMORY_DB": str(tmp_path / "lazy_sdk.db"),
        "ADFORGE_DB_PATH": str(tmp_path / "lazy_sdk.db"),
    }
    code = (
        "import sys; from agent.llm import get_llm_provider; "
        "llm = get_llm_provider(); out = llm.complete('ping'); "
        "assert 'mock' in out.lower(); "
        "assert 'anthropic' not in sys.modules, 'anthropic eagerly imported'; "
        "assert 'openai' not in sys.modules, 'openai eagerly imported'"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Lazy SDK import check failed: {proc.stderr}"


async def test_t1_a05_mock_llm_complete_with_meta_sync_and_async() -> None:
    """F03: complete_with_meta and acomplete_with_meta return LLMResponse + LLMUsage telemetry."""
    get_llm_provider = require_attr("agent.llm", "get_llm_provider")
    llm_response_cls = require_attr("agent.llm", "LLMResponse")
    llm_usage_cls = require_attr("agent.llm", "LLMUsage")
    llm = get_llm_provider()

    sync_resp = llm.complete_with_meta(
        "Write positioning note",
        system="Bilingual strategist",
        temperature=0.5,
        max_tokens=512,
        json_mode=False,
    )
    async_resp = await llm.acomplete_with_meta(
        "Write positioning note",
        system="Bilingual strategist",
        temperature=0.5,
        max_tokens=512,
        json_mode=False,
    )

    for resp in (sync_resp, async_resp):
        assert isinstance(resp, llm_response_cls)
        assert isinstance(resp.text, str) and len(resp.text.strip()) > 0
        assert isinstance(resp.usage, llm_usage_cls)
        assert resp.usage.provider == "mock"
        assert resp.usage.attempts >= 1
        assert resp.usage.latency_ms >= 0.0
        assert resp.usage.input_tokens >= 0
        assert resp.usage.output_tokens >= 0
        assert resp.usage.estimated_cost_usd >= 0.0


async def test_t1_a06_mock_llm_complete_structured_sync_and_async() -> None:
    """F03: complete_structured and acomplete_structured return typed Pydantic model + LLMUsage."""
    get_llm_provider = require_attr("agent.llm", "get_llm_provider")
    llm_usage_cls = require_attr("agent.llm", "LLMUsage")
    llm = get_llm_provider()

    class SampleDraft(BaseModel):
        headline: str
        cta: str

    fallback = lambda: SampleDraft(headline="Bright Desk", cta="Shop Now")  # noqa: E731

    sync_parsed, sync_usage = llm.complete_structured("Draft headline", SampleDraft, fallback_fn=fallback)
    async_parsed, async_usage = await llm.acomplete_structured("Draft headline", SampleDraft, fallback_fn=fallback)

    for parsed, usage in ((sync_parsed, sync_usage), (async_parsed, async_usage)):
        assert isinstance(parsed, SampleDraft)
        assert parsed.headline == "Bright Desk"
        assert parsed.cta == "Shop Now"
        assert isinstance(usage, llm_usage_cls)
        assert usage.provider == "mock"
        assert isinstance(usage.model, str) and len(usage.model.strip()) > 0


# =============================================================================
# Group B: Unified Bilingual Schemas & SQLite Storage (F02, F04) — 6 Tests
# =============================================================================


def test_t1_b01_brand_kit_full_template_ingestion_and_hex_normalization(shipped_fixtures: dict[str, Any]) -> None:
    """F02/INV-4: BrandKit.from_template_dict ingests full bilingual template and normalizes shorthand hex."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    data = json.loads(shipped_fixtures["example_brand_kit_path"].read_text(encoding="utf-8"))

    kit = brand_kit_cls.from_template_dict(data)
    assert kit.brand_name
    assert kit.brand_name_ar
    assert kit.brand_name_en
    assert kit.tone
    assert kit.target_audience
    assert kit.visual_style
    assert len(kit.forbidden_claims) > 0
    assert len(kit.voice_dos) > 0
    assert len(kit.voice_donts) > 0
    assert len(kit.example_phrases_en) > 0
    assert len(kit.example_phrases_ar) > 0
    assert len(kit.brand_values) > 0
    assert len(kit.compliance_rules) > 0
    assert isinstance(kit.extended_data, dict) and len(kit.extended_data) > 0

    short_kit = brand_kit_cls(primary_color="#0fa", secondary_color="#f50", accent_color="#123")
    assert short_kit.primary_color.upper() == "#00FFAA"
    assert short_kit.secondary_color.upper() == "#FF5500"
    assert short_kit.accent_color.upper() == "#112233"


def test_t1_b02_brand_kit_and_brand_profile_bidirectional_roundtrip() -> None:
    """F02/INV-6: BrandKit <-> BrandProfile bidirectional conversion preserves all 6 core fields."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    brand_profile_cls = require_attr("tools.brand_memory", "BrandProfile")

    profile = brand_profile_cls(
        brand_name="Roundtrip Store",
        tone="bold",
        target_audience="gamers",
        forbidden_words=["cheap", "معجزة"],
        visual_style="neon studio",
        language="bilingual",
    )

    kit = brand_kit_cls.from_brand_profile(profile)
    assert kit.brand_name == profile.brand_name
    assert kit.tone == profile.tone
    assert kit.target_audience == profile.target_audience
    assert kit.visual_style == profile.visual_style
    assert kit.languages == "bilingual"
    assert set(profile.forbidden_words).issubset(set(kit.forbidden_claims))

    back = kit.to_brand_profile()
    assert isinstance(back, brand_profile_cls)
    assert back.brand_name == profile.brand_name
    assert back.tone == profile.tone
    assert back.target_audience == profile.target_audience
    assert set(profile.forbidden_words).issubset(set(back.forbidden_words))
    assert back.visual_style == profile.visual_style
    assert back.language == profile.language


def test_t1_b03_product_brief_ad_variant_x_platform_and_critic_v2_schemas(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """F02: v2 ProductBrief, AdVariant ('x'), CriticIssue, CriticReport, CampaignPlan validate and round-trip."""
    product_brief_cls = require_attr("models.schemas", "ProductBrief")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    critic_issue_cls = require_attr("models.schemas", "CriticIssue")
    critic_report_cls = require_attr("models.schemas", "CriticReport")
    campaign_plan_cls = require_attr("models.schemas", "CampaignPlan")

    brief = product_brief_cls(
        product_name="Smart Desk Lamp",
        description="LED lamp with charger",
        price=149.0,
        currency="SAR",
        category="home_office",
        target_cpa=25.0,
        target_roas=4.0,
        guarantee="30-day return",
        shipping_offer="Free shipping over 199 SAR",
        social_proof="Rated 4.9/5 by 1,200 buyers",
        discount_percent=25,
        landing_page_url="https://example.com/lamp",
        objective="conversions",
        monthly_budget=3000.0,
    )
    assert product_brief_cls.model_validate(brief.model_dump()).category == "home_office"

    variant = ad_variant_cls(
        variant_id="x-en-1",
        platform="x",
        language="en",
        funnel_stage="BOF",
        persona="Primary Buyer",
        headline="Smart Desk Lamp",
        primary_text="Upgrade your desk lighting with built-in wireless charging.",
        description="Free shipping today.",
        cta="Shop Now",
        headlines=["H1", "H2", "H3"],
        descriptions=["D1", "D2"],
        keywords=["led lamp"],
        hashtags=["#DeskSetup"],
        display_paths=["shop", "lamp"],
        utm_url="https://example.com/lamp?utm_source=x",
    )
    assert ad_variant_cls.model_validate(variant.model_dump()).platform == "x"

    issue = critic_issue_cls(
        severity="warning",
        category="editorial",
        variant_id="x-en-1",
        field="headline",
        message="Consider stronger benefit hook",
        suggestion="Add lighting benefit",
    )
    report = critic_report_cls(
        score=92,
        passed=True,
        issues=[issue],
        variant_scores={"x-en-1": 92},
        rubric={"compliance": 100, "clarity": 90},
        blockers_count=0,
    )
    assert critic_report_cls.model_validate(report.model_dump()).blockers_count == 0

    plan = campaign_plan_cls(
        campaign_id="camp_v2_schema",
        brand=brand_kit_factory(),
        product=brief,
        variants=[variant],
        critic=report,
    )
    assert plan.schema_version == "2.0"
    assert hasattr(plan, "provider")
    assert hasattr(plan, "model_name")
    assert hasattr(plan, "platform_budget_split")
    assert hasattr(plan, "projected_kpis")
    assert hasattr(plan, "telemetry")
    assert campaign_plan_cls.model_validate(plan.model_dump()).schema_version == "2.0"


def test_t1_b04_unified_storage_brand_cross_visibility_and_upsert(db_path: Path) -> None:
    """F04/INV-6: BrandMemory and CampaignStore share unified brands table with upsert and delete."""
    brand_memory_cls = require_attr("tools.brand_memory", "BrandMemory")
    brand_profile_cls = require_attr("tools.brand_memory", "BrandProfile")
    store_cls = require_attr("storage.db", "CampaignStore")

    memory = brand_memory_cls(db_path)
    store = store_cls(db_path)

    memory.save(
        brand_profile_cls(
            brand_name="Alpha Unified Store",
            tone="warm and direct",
            target_audience="GCC shoppers",
            forbidden_words=["cheap", "miracle"],
            visual_style="clean studio",
            language="bilingual",
        )
    )
    alpha = store.get_brand("Alpha Unified Store")
    assert alpha is not None
    assert any(b.get("brand_name") == "Alpha Unified Store" for b in store.list_brands())

    store.save_brand(
        {
            "brand_name": "Beta Studio Store",
            "tone": "modern",
            "target_audience": "founders",
            "forbidden_claims": ["guaranteed results"],
            "primary_color": "#0F172A",
            "secondary_color": "#F59E0B",
            "accent_color": "#38BDF8",
            "languages": "en",
        }
    )
    beta = memory.get("Beta Studio Store")
    assert beta is not None
    assert any(p.brand_name == "Beta Studio Store" for p in memory.list())

    # Upsert in place without duplicating rows
    store.save_brand(
        {
            "brand_name": "Beta Studio Store",
            "tone": "minimalist luxury",
            "target_audience": "founders",
            "forbidden_claims": ["guaranteed results"],
            "primary_color": "#0F172A",
            "secondary_color": "#F59E0B",
            "accent_color": "#38BDF8",
            "languages": "en",
        }
    )
    beta_matches = [b for b in store.list_brands() if b.get("brand_name") == "Beta Studio Store"]
    assert len(beta_matches) == 1
    assert store.get_brand("Beta Studio Store")["tone"] == "minimalist luxury"

    assert store.delete_brand("Alpha Unified Store") is True
    assert store.get_brand("Alpha Unified Store") is None
    assert memory.get("Alpha Unified Store") is None


def test_t1_b05_campaign_store_crud_pagination_search_history_and_cascade(
    db_path: Path,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F04: CampaignStore supports ping, pagination, brand/search filtering, audits, optimizations and FK cascade."""
    store_cls = require_attr("storage.db", "CampaignStore")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")

    store = store_cls(db_path)
    assert store.ping() is True

    p1 = run_campaign(
        brand_kit_factory(brand_name="Brand One"),
        product_brief_factory(product_name="Alpha Desk Lamp"),
        platforms=["meta_feed"],
        store=store,
    )
    p2 = run_campaign(
        brand_kit_factory(brand_name="Brand One"),
        product_brief_factory(product_name="Beta Coffee Grinder"),
        platforms=["meta_feed"],
        store=store,
    )
    p3 = run_campaign(
        brand_kit_factory(brand_name="Brand Two"),
        product_brief_factory(product_name="Gamma Travel Mug"),
        platforms=["google_search"],
        store=store,
    )
    cid1 = p1["campaign_id"]
    store.save_optimization(cid1, {"summary": {"variants": 2, "blended_roas": 4.2}, "round2_variants": []})

    page1 = store.list_campaigns(limit=2, offset=0)
    page2 = store.list_campaigns(limit=2, offset=2)
    assert len(page1) == 2
    assert len(page2) == 1
    assert {c["campaign_id"] for c in page1 + page2} == {cid1, p2["campaign_id"], p3["campaign_id"]}

    brand_two_rows = store.list_campaigns(brand_name="Brand Two")
    assert len(brand_two_rows) == 1
    assert brand_two_rows[0]["campaign_id"] == p3["campaign_id"]

    search_rows = store.list_campaigns(q="Coffee Grinder")
    assert len(search_rows) == 1
    assert search_rows[0]["campaign_id"] == p2["campaign_id"]

    assert len(store.get_audits(cid1)) >= 1
    assert len(store.get_optimizations(cid1)) == 1

    assert store.delete_campaign(cid1) is True
    assert store.get_campaign(cid1) is None
    assert store.get_audits(cid1) == []
    assert store.get_optimizations(cid1) == []


async def test_t1_b06_campaign_store_async_atomic_save_and_get(
    db_path: Path,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F04: asave_campaign persists campaign, variants and critic_audits atomically."""
    store_cls = require_attr("storage.db", "CampaignStore")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")

    store = store_cls(db_path)
    plan = run_campaign(
        brand_kit_factory(),
        product_brief_factory(),
        platforms=["meta_feed", "google_search"],
        store=None,
    )

    cid = await store.asave_campaign(plan)
    assert cid == plan["campaign_id"]

    loaded = await store.aget_campaign(cid)
    assert loaded is not None
    assert len(loaded["variants"]) == len(plan["variants"])
    assert len(store.get_audits(cid)) >= 1


# =============================================================================
# Group C: Multi-Agent Campaign Studio (F06, F07, F08) — 6 Tests
# =============================================================================


def test_t1_c01_strategist_objective_driven_funnel_platform_budgets_and_kpis(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F06/INV-4: Strategist builds objective-driven funnel splits, platform budgets, KPIs, personas & bilingual angles."""
    build_strategy = require_attr("agents.strategist", "build_strategy")
    brand = brand_kit_factory()
    platforms = ["meta_feed", "tiktok", "google_search", "x"]

    strategies = {
        obj: build_strategy(brand, product_brief_factory(objective=obj, monthly_budget=3000.0), platforms=platforms)
        for obj in ("awareness", "traffic", "conversions")
    }

    for obj, strat in strategies.items():
        funnel = strat["funnel_budget_split"]
        total_pct = sum(_extract_funnel_pct(funnel, s) for s in ("TOF", "MOF", "BOF"))
        assert total_pct == pytest.approx(100.0, abs=0.5), f"{obj} funnel percentages must sum to 100"

        entries = _extract_platform_entries(strat["platform_budget_split"])
        assert {e["platform"] for e in entries} == set(platforms)
        total_monthly = sum(float(e.get("monthly_amount", e.get("amount", 0.0))) for e in entries)
        assert total_monthly == pytest.approx(3000.0, rel=0.02)
        for entry in entries:
            assert float(entry["daily_amount"]) > 0.0
            assert isinstance(entry["learning_phase_ok"], bool)

        kpis = strat["projected_kpis"]
        assert isinstance(kpis, dict) and len(kpis) >= 1
        assert any(isinstance(v, (int, float)) and v > 0 for v in kpis.values())

        assert len(strat["personas"]) >= 3
        angles = strat["angles"]
        assert len(angles) == 4
        assert {a.get("angle") or a.get("name") for a in angles} == {
            "pain-point",
            "transformation",
            "social-proof",
            "urgency",
        }
        for angle in angles:
            assert isinstance(angle.get("message_en"), str) and angle["message_en"].strip()
            assert isinstance(angle.get("message_ar"), str) and has_arabic(angle["message_ar"])

    assert _extract_funnel_pct(strategies["awareness"]["funnel_budget_split"], "TOF") > _extract_funnel_pct(
        strategies["conversions"]["funnel_budget_split"], "TOF"
    )
    assert _extract_funnel_pct(strategies["conversions"]["funnel_budget_split"], "BOF") > _extract_funnel_pct(
        strategies["awareness"]["funnel_budget_split"], "BOF"
    )


def test_t1_c02_creative_six_platforms_bilingual_native_structures(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F07/INV-4: Creative generates 12 bilingual native variants across all 6 platforms."""
    build_strategy = require_attr("agents.strategist", "build_strategy")
    generate_variants = require_attr("agents.creative", "generate_variants")

    brand = brand_kit_factory()
    product = product_brief_factory()
    platforms = list(ALL_PLATFORMS)
    strategy = build_strategy(brand, product, platforms=platforms)
    variants = generate_variants(brand, product, platforms=platforms, strategy=strategy)

    assert len(variants) == 12
    assert {v.platform for v in variants} == set(ALL_PLATFORMS)
    assert {v.language for v in variants} == {"en", "ar"}

    for v in variants:
        if v.platform == "google_search":
            assert "utm_medium=cpc" in v.utm_url
            assert len(v.headlines) >= 3
            assert all(len(h) <= 30 and "!" not in h for h in v.headlines)
            assert len(v.descriptions) >= 2
            assert all(len(d) <= 90 for d in v.descriptions)
            assert not v.video_prompt
        elif v.platform in ("meta_reels", "tiktok", "snapchat"):
            assert len(v.storyboard) >= 3 or bool(v.video_prompt)
            if v.platform == "tiktok":
                assert len(v.primary_text) <= 100
            if v.platform == "snapchat":
                assert len(v.headline) <= 34
        elif v.platform == "x":
            assert len(v.primary_text) <= 280
            assert len(v.headline) <= 70


def test_t1_c03_creative_variants_per_platform_and_angle_distinctness(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F07: variants_per_platform=2 yields distinct angle copy without forbidden claims."""
    build_strategy = require_attr("agents.strategist", "build_strategy")
    generate_variants = require_attr("agents.creative", "generate_variants")

    brand = brand_kit_factory(languages="en", forbidden_claims=["miracle", "cheap"])
    product = product_brief_factory()
    platforms = ["meta_feed", "tiktok"]
    strategy = build_strategy(brand, product, platforms=platforms)
    variants = generate_variants(brand, product, platforms=platforms, strategy=strategy, variants_per_platform=2)

    assert len(variants) == 4
    assert len({v.hook.strip().lower() for v in variants}) >= 2
    assert len({v.primary_text.strip().lower() for v in variants}) >= 2
    for v in variants:
        combined = " ".join([v.hook, v.primary_text, v.headline, v.description, v.cta]).lower()
        assert "miracle" not in combined
        assert "cheap" not in combined


def test_t1_c04_orchestrator_sync_run_campaign_v2_plan_telemetry_and_store(
    db_path: Path,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F08/INV-1: Sync run_campaign returns v2 plan with telemetry, trace, passing critic, and persists to store."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    store_cls = require_attr("storage.db", "CampaignStore")
    store = store_cls(db_path)

    plan = run_campaign(
        brand_kit_factory(),
        product_brief_factory(),
        platforms=["meta_feed", "google_search", "x"],
        store=store,
    )

    assert plan["schema_version"] == "2.0"
    assert plan["provider"] == "mock"
    assert plan["campaign_id"]
    assert plan["model_name"]
    assert plan["platform_budget_split"]
    assert plan["projected_kpis"]
    assert isinstance(plan["telemetry"], dict)
    assert len(plan["variants"]) == 6
    assert {v["language"] for v in plan["variants"]} == {"en", "ar"}
    assert plan["critic"]["passed"] is True
    assert plan["critic"]["blockers_count"] == 0

    trace_agents = {str(item.get("agent", "")).lower() for item in plan["trace"]}
    for expected in ("strategist", "creative", "critic"):
        assert any(expected in a for a in trace_agents), f"Trace missing {expected}: {trace_agents}"

    saved = store.get_campaign(plan["campaign_id"])
    assert saved is not None
    assert saved["campaign_id"] == plan["campaign_id"]


async def test_t1_c05_orchestrator_async_arun_campaign_and_event_hook(
    db_path: Path,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F08: Async arun_campaign emits agent events via event_hook and persists atomically."""
    arun_campaign = require_attr("agents.orchestrator", "arun_campaign")
    store_cls = require_attr("storage.db", "CampaignStore")
    store = store_cls(db_path)
    events: list[Any] = []

    plan = await arun_campaign(
        brand_kit_factory(),
        product_brief_factory(),
        platforms=["meta_feed", "tiktok"],
        store=store,
        event_hook=events.append,
    )

    assert plan["schema_version"] == "2.0"
    assert plan["critic"]["passed"] is True
    assert len(plan["variants"]) == 4
    assert len(events) >= 3

    event_blob = json.dumps(events, default=str).lower()
    for stage in ("strategist", "creative", "critic"):
        assert stage in event_blob, f"event_hook missing '{stage}' lifecycle event"

    saved = await store.aget_campaign(plan["campaign_id"])
    assert saved is not None
    assert len(saved["variants"]) == 4


def test_t1_c06_orchestrator_auto_revision_and_explicit_empty_initial_variants(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F08: Orchestrator auto-revises non-compliant initial_variants and honors explicit initial_variants=[]."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    brand = brand_kit_factory()
    product = product_brief_factory()

    bad_variant = ad_variant_cls(
        variant_id="g-bad-1",
        platform="google_search",
        language="en",
        hook="Guaranteed results for every desk",
        primary_text="Get guaranteed results immediately with our lamp",
        headline="A" * 65,
        description="Solid eye-care lighting for home offices.",
        cta="Shop Now",
        utm_url="https://example.com/lamp?utm_source=google&utm_medium=cpc",
    )

    revised_plan = run_campaign(
        brand,
        product,
        platforms=["google_search"],
        max_revisions=2,
        initial_variants=[bad_variant],
    )
    assert revised_plan["revisions"] >= 1
    assert revised_plan["critic"]["passed"] is True
    assert revised_plan["critic"]["blockers_count"] == 0
    for v in revised_plan["variants"]:
        joined = " ".join(str(v.get(f, "")) for f in ("hook", "primary_text", "headline", "description")).lower()
        assert "guaranteed results" not in joined

    empty_plan = run_campaign(
        brand,
        product,
        platforms=["meta_feed"],
        initial_variants=[],
    )
    assert empty_plan["variants"] == []


# =============================================================================
# Group D: 6-Platform Compliance & Critic Audit/Revision (F05) — 6 Tests
# =============================================================================


def test_t1_d01_platform_specs_and_limits_all_six_platforms() -> None:
    """F05/INV-6: PLATFORM_SPECS and backward-compatible LIMITS cover all 6 platforms; BANNED_CLAIMS is bilingual."""
    platform_specs = require_attr("agents.compliance", "PLATFORM_SPECS")
    limits = require_attr("agents.critic", "LIMITS")
    banned_claims = require_attr("agents.critic", "BANNED_CLAIMS")

    assert set(ALL_PLATFORMS).issubset(set(platform_specs.keys()))
    assert set(ALL_PLATFORMS).issubset(set(limits.keys()))

    assert limits["google_search"]["headline"] <= 30
    assert limits["snapchat"]["headline"] <= 34
    assert limits["tiktok"]["primary_text"] <= 100
    assert limits["x"]["primary_text"] <= 280

    has_en = any(isinstance(c, str) and c.isascii() for c in banned_claims)
    has_ar = any(isinstance(c, str) and has_arabic(c) for c in banned_claims)
    assert has_en and has_ar, "BANNED_CLAIMS must include both English and Arabic prohibited phrases"


def test_t1_d02_arabic_normalization_word_boundaries_and_scrubber() -> None:
    """F05/INV-4: Arabic normalization, word-boundary phrase matching (no 'cure'/'secure' FP), and scrubber."""
    normalize_arabic = require_attr("agents.compliance", "normalize_arabic")
    contains_phrase = require_attr("agents.compliance", "contains_phrase")
    scrub_prohibited = require_attr("agents.compliance", "scrub_prohibited")

    norm1 = normalize_arabic("فَعّالٌ")
    assert "\u064e" not in norm1 and "\u0651" not in norm1 and "\u064c" not in norm1

    norm2 = normalize_arabic("أفضل إطلالة آمنة مـعـجـزة")
    assert "\u0640" not in norm2
    assert "أ" not in norm2 and "إ" not in norm2 and "آ" not in norm2
    assert "ة" not in norm2

    assert contains_phrase("Curated secure manicure kit", "cure") is False
    assert contains_phrase("Miracle cure for acne", "cure") is True
    assert contains_phrase("هذا المنتج فعال 100% اليوم", "فعّال 100%") is True

    scrubbed = scrub_prohibited("Best miracle glow serum with secure payment", ["miracle", "cure"])
    assert "miracle" not in scrubbed.lower()
    assert "secure" in scrubbed.lower()


def test_t1_d03_audit_clean_six_platform_variants_passes_with_rubric(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """F05: Six clean compliant variants across all 6 platforms pass audit_variants with rubric & scores."""
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    audit_variants = require_attr("agents.critic", "audit_variants")

    variants = [
        ad_variant_cls(
            variant_id="v-meta-feed",
            platform="meta_feed",
            language="en",
            hook="Work longer without eye fatigue",
            primary_text="Balanced warm LED desk light with integrated 15W wireless charging.",
            headline="Smart Eye-Care Desk Lamp",
            description="30-day returns and fast delivery.",
            cta="Shop Now",
            utm_url="https://example.com/lamp?utm_source=meta_feed&utm_medium=paid_social",
        ),
        ad_variant_cls(
            variant_id="v-meta-reels",
            platform="meta_reels",
            language="ar",
            hook="وداعا لإجهاد العين أثناء العمل",
            primary_text="إضاءة مكتب مريحة للعين مع شحن لاسلكي سريع وتصميم أنيق.",
            headline="مصباح مكتب ذكي",
            description="توصيل سريع داخل المملكة.",
            cta="اطلب الآن",
            utm_url="https://example.com/ar/lamp?utm_source=meta_reels&utm_medium=paid_social",
        ),
        ad_variant_cls(
            variant_id="v-tiktok",
            platform="tiktok",
            language="en",
            hook="Cleaner desk in ten seconds",
            primary_text="Wireless charger + eye-care LED lamp in one minimalist frame.",
            headline="Minimalist Desk Upgrade",
            description="20% off first order.",
            cta="Shop Now",
            utm_url="https://example.com/lamp?utm_source=tiktok&utm_medium=paid_social",
        ),
        ad_variant_cls(
            variant_id="v-snapchat",
            platform="snapchat",
            language="ar",
            hook="نور مكتبك بلمسة عصرية",
            primary_text="إضاءة هادئة وشاحن لاسلكي في جهاز واحد.",
            headline="مصباح ذكي للمكتب",
            description="شحن سريع خلال 48 ساعة.",
            cta="تسوق الآن",
            utm_url="https://example.com/ar/lamp?utm_source=snapchat&utm_medium=paid_social",
        ),
        ad_variant_cls(
            variant_id="v-google",
            platform="google_search",
            language="en",
            hook="Eye-care desk lighting",
            primary_text="Flicker-free LED lamp with 15W wireless charging pad.",
            headline="Smart LED Desk Lamp",
            description="Flicker-free desk lighting with built-in wireless charger and 30-day returns.",
            cta="Order Online",
            headlines=["Smart LED Desk Lamp", "15W Wireless Charger", "Eye-Care Lighting"],
            descriptions=[
                "Flicker-free desk lighting with built-in wireless charger.",
                "Fast tracked shipping and simple 30-day returns.",
            ],
            utm_url="https://example.com/lamp?utm_source=google_search&utm_medium=cpc",
        ),
        ad_variant_cls(
            variant_id="v-x",
            platform="x",
            language="en",
            hook="One cable less on your desk",
            primary_text="Warm eye-care LED lamp with built-in 15W wireless charging pad. #DeskSetup",
            headline="Smart Eye-Care Lamp",
            description="Launch offer active.",
            cta="Learn More",
            hashtags=["#DeskSetup"],
            utm_url="https://example.com/lamp?utm_source=x&utm_medium=paid_social",
        ),
    ]

    report = audit_variants(variants, brand=brand_kit_factory())
    assert report.passed is True
    assert report.blockers_count == 0
    assert report.score >= 85
    assert report.policy_flags == []
    assert report.char_limit_violations == []
    assert set(report.variant_scores.keys()) == {v.variant_id for v in variants}
    assert isinstance(report.rubric, dict) and len(report.rubric) >= 1


def test_t1_d04_audit_zero_blocker_hard_gate_on_single_prohibited_claim(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """F05: Single prohibited claim (EN or AR) triggers hard blocker gate and prevents passing."""
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    audit_variants = require_attr("agents.critic", "audit_variants")
    brand = brand_kit_factory()

    en_var = ad_variant_cls(
        variant_id="en-banned",
        platform="meta_feed",
        language="en",
        hook="Brighter workspace",
        primary_text="Order now for guaranteed results on day one.",
        headline="Smart Desk Lamp",
        description="Tracked shipping.",
        cta="Shop Now",
        utm_url="https://example.com/lamp",
    )
    ar_var = ad_variant_cls(
        variant_id="ar-banned",
        platform="meta_feed",
        language="ar",
        hook="إضاءة حديثة",
        primary_text="منتج يعطي نتائج مضمونة من أول استخدام.",
        headline="مصباح مكتب ذكي",
        description="توصيل سريع.",
        cta="اطلب الآن",
        utm_url="https://example.com/ar/lamp",
    )

    for variant in (en_var, ar_var):
        report = audit_variants([variant], brand=brand)
        assert report.blockers_count >= 1
        assert report.passed is False
        assert len(report.policy_flags) >= 1
        assert any(issue.severity == "blocker" for issue in report.issues)


def test_t1_d05_audit_platform_editorial_rules_google_exclamation_and_snapchat_limit(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """F05: Google Search headline exclamation mark and Snapchat >34-char headline fail audit."""
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    audit_variants = require_attr("agents.critic", "audit_variants")

    g_var = ad_variant_cls(
        variant_id="g-excl-1",
        platform="google_search",
        language="en",
        hook="Smart lighting",
        primary_text="LED desk lamp with wireless charger.",
        headline="Buy Smart Lamp Now!",
        description="Tracked delivery and 30-day returns.",
        cta="Shop Now",
        utm_url="https://example.com/lamp?utm_medium=cpc",
    )
    s_var = ad_variant_cls(
        variant_id="snap-long-1",
        platform="snapchat",
        language="en",
        hook="Better desk light",
        primary_text="Compact LED lamp.",
        headline="A" * 48,
        description="Fast shipping.",
        cta="Shop Now",
        utm_url="https://example.com/lamp",
    )

    report = audit_variants([g_var, s_var], brand=brand_kit_factory())
    assert report.passed is False
    assert report.blockers_count >= 1
    issue_ids = {issue.variant_id for issue in report.issues}
    assert "g-excl-1" in issue_ids
    assert "snap-long-1" in issue_ids
    assert len(report.char_limit_violations) >= 1


def test_t1_d06_revise_variants_safe_replacement_and_clean_re_audit(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F05: revise_variants never restores banned claims, fills empty CTA, truncates <=30, and passes re-audit."""
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    audit_variants = require_attr("agents.critic", "audit_variants")
    revise_variants = require_attr("agents.critic", "revise_variants")

    brand = brand_kit_factory()
    product = product_brief_factory()
    bad = [
        ad_variant_cls(
            variant_id="rev-1",
            platform="google_search",
            language="en",
            hook="miracle",
            primary_text="100% effective",
            headline="Discover our incredible desk lighting solution today right now!",
            description="Eye-care LED desk lamp.",
            cta="",
            utm_url="https://example.com/lamp?utm_medium=cpc",
        )
    ]

    initial_report = audit_variants(bad, brand=brand)
    assert initial_report.passed is False

    revised = revise_variants(bad, brand, report=initial_report, product=product)
    assert len(revised) == 1
    v = revised[0]
    combined = " ".join([v.hook, v.primary_text, v.headline, v.description, v.cta]).lower()
    assert "miracle" not in combined
    assert "100% effective" not in combined
    assert "!" not in v.headline
    assert v.hook.strip() != ""
    assert v.primary_text.strip() != ""
    assert v.cta.strip() != ""
    assert len(v.headline) <= 30

    re_audit = audit_variants(revised, brand=brand)
    assert re_audit.passed is True
    assert re_audit.blockers_count == 0


# =============================================================================
# Group E: Closed-Loop Performance Optimizer (F09) — 5 Tests
# =============================================================================


def test_t1_e01_optimize_shipped_sample_metrics_csv_as_file_and_raw_text(
    shipped_fixtures: dict[str, Any],
) -> None:
    """F09: Shipped 297-byte sample_metrics.csv parses identically as file and raw text with accurate totals."""
    parse_file = require_attr("agents.optimizer", "parse_metrics_csv_file")
    parse_text = require_attr("agents.optimizer", "parse_metrics_csv_text")
    optimize_csv_text = require_attr("agents.optimizer", "optimize_csv_text")
    optimize = require_attr("agents.optimizer", "optimize")

    file_rows = parse_file(shipped_fixtures["sample_metrics_path"])
    text_rows = parse_text(shipped_fixtures["sample_metrics_text"])
    assert len(file_rows) == 5
    assert len(text_rows) == 5

    for f_row, t_row in zip(file_rows, text_rows):
        assert f_row.variant_id == t_row.variant_id
        assert f_row.ctr == pytest.approx(t_row.ctr)
        assert f_row.cpc == pytest.approx(t_row.cpc)
        assert f_row.cpa == pytest.approx(t_row.cpa)
        assert f_row.roas == pytest.approx(t_row.roas)
        assert f_row.cvr == pytest.approx(t_row.cvr)
        assert f_row.cpm == pytest.approx(t_row.cpm)
        assert f_row.aov == pytest.approx(t_row.aov)

    res_text = optimize_csv_text(shipped_fixtures["sample_metrics_text"])
    res_file = optimize(shipped_fixtures["sample_metrics_path"])
    for res in (res_text, res_file):
        assert res["summary"]["variants"] == 5
        assert res["summary"]["total_spend"] == pytest.approx(1300.0)
        assert res["summary"]["total_revenue"] == pytest.approx(4300.0)
        assert res["summary"]["winners"] >= 1
        assert len(res["round2_variants"]) >= 1


def test_t1_e02_optimizer_utf8_bom_currency_commas_and_platform_column_aliases(
    metrics_csv_builder: Callable[..., str],
) -> None:
    """F09: parse_metrics_csv_text handles UTF-8 BOM, currency symbols, comma numbers, and Meta column aliases."""
    parse_text = require_attr("agents.optimizer", "parse_metrics_csv_text")
    csv_text = metrics_csv_builder(
        [
            {
                "variant_id": "meta-bom-1",
                "platform": "meta_feed",
                "impressions": "15,000",
                "clicks": "450",
                "spend": "$250.00",
                "conversions": "25",
                "revenue": "SAR 1,250.50",
            }
        ],
        bom=True,
        header_style="meta_aliases",
    )

    rows = parse_text(csv_text)
    assert len(rows) == 1
    row = rows[0]
    assert row.variant_id == "meta-bom-1"
    assert not row.variant_id.startswith("\ufeff")
    assert row.impressions == 15000
    assert row.clicks == 450
    assert row.spend == pytest.approx(250.0)
    assert row.revenue == pytest.approx(1250.5)
    assert row.roas == pytest.approx(5.002, rel=1e-2)


def test_t1_e03_optimizer_sample_size_gating_classifies_low_volume_as_learning(
    metrics_csv_builder: Callable[..., str],
) -> None:
    """F02/F09: High-ROAS low-volume variant is gated as learning/gather_data rather than false winner."""
    optimize_csv_text = require_attr("agents.optimizer", "optimize_csv_text")
    csv_text = metrics_csv_builder(
        [
            {
                "variant_id": "win-1",
                "platform": "meta_feed",
                "impressions": 20000,
                "clicks": 600,
                "spend": 300,
                "conversions": 60,
                "revenue": 1800,
            },
            {
                "variant_id": "fat-1",
                "platform": "tiktok",
                "impressions": 25000,
                "clicks": 100,
                "spend": 200,
                "conversions": 4,
                "revenue": 100,
            },
            {
                "variant_id": "low-vol-1",
                "platform": "snapchat",
                "impressions": 80,
                "clicks": 2,
                "spend": 4,
                "conversions": 1,
                "revenue": 100,
            },
        ]
    )

    result = optimize_csv_text(csv_text)
    by_id = {m["variant_id"]: m for m in result["metrics"]}

    assert by_id["low-vol-1"]["sample_sufficient"] is False
    assert by_id["low-vol-1"]["classification"] == "learning"
    assert by_id["low-vol-1"]["action"] == "gather_data"

    assert by_id["win-1"]["sample_sufficient"] is True
    assert by_id["win-1"]["classification"] == "winner"
    assert by_id["win-1"]["action"] == "scale"

    assert by_id["fat-1"]["classification"] == "fatigued"
    assert by_id["fat-1"]["action"] in ("refresh", "pause")


def test_t1_e04_optimizer_blended_portfolio_kpis_and_budget_reallocation(
    metrics_csv_builder: Callable[..., str],
) -> None:
    """F09: Optimizer computes blended portfolio KPIs and per-variant budget reallocation recommendations."""
    optimize_csv_text = require_attr("agents.optimizer", "optimize_csv_text")
    result = optimize_csv_text(metrics_csv_builder(), target_roas=3.0)

    summary = result["summary"]
    for key in (
        "blended_ctr",
        "blended_cpc",
        "blended_cpa",
        "blended_roas",
        "total_impressions",
        "total_clicks",
        "total_conversions",
        "total_spend",
        "total_revenue",
        "learning",
    ):
        assert key in summary, f"Optimizer summary missing '{key}'"

    assert summary["blended_roas"] == pytest.approx(
        summary["total_revenue"] / summary["total_spend"],
        rel=1e-2,
    )

    reallocation = result["budget_reallocation"]
    assert isinstance(reallocation, list) and len(reallocation) == summary["variants"]
    valid_actions = {"scale", "hold", "refresh", "pause", "gather_data"}
    for row in reallocation:
        assert row["variant_id"]
        assert row["action"] in valid_actions
        assert isinstance(row["budget_delta_percent"], (int, float))
        assert isinstance(row["rationale"], str) and row["rationale"].strip()


def test_t1_e05_optimizer_closed_loop_campaign_aware_round2_critic_audited(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
    metrics_csv_builder: Callable[..., str],
) -> None:
    """F09: Closed-loop optimize_csv_text(..., campaign_plan=plan) produces Critic-compliant Round 2 variants."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    optimize_csv_text = require_attr("agents.optimizer", "optimize_csv_text")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    brand = brand_kit_factory()
    plan = run_campaign(brand, product_brief_factory(), platforms=["meta_feed", "tiktok"])
    v0, v1 = plan["variants"][0], plan["variants"][1]

    csv_text = metrics_csv_builder(
        [
            {
                "variant_id": v0["variant_id"],
                "platform": v0["platform"],
                "impressions": 22000,
                "clicks": 700,
                "spend": 280,
                "conversions": 65,
                "revenue": 1950,
            },
            {
                "variant_id": v1["variant_id"],
                "platform": v1["platform"],
                "impressions": 30000,
                "clicks": 150,
                "spend": 250,
                "conversions": 5,
                "revenue": 150,
            },
        ]
    )

    result = optimize_csv_text(csv_text, campaign_plan=plan)
    round2 = result["round2_variants"]
    assert isinstance(round2, list) and len(round2) >= 1

    # Verify Round 2 variants are valid and pass Critic compliance with zero blockers
    valid_variants = []
    for item in round2:
        if isinstance(item, dict) and {"platform", "headline", "primary_text"}.issubset(item.keys()):
            candidate = dict(item)
            candidate.setdefault("variant_id", f"r2-{len(valid_variants) + 1}")
            candidate.setdefault("cta", "Shop Now")
            candidate.setdefault("utm_url", "https://example.com/smart-desk-lamp")
            valid_variants.append(ad_variant_cls.model_validate(candidate))
    if valid_variants:
        audit = audit_variants(valid_variants, brand=brand)
        assert audit.blockers_count == 0
    else:
        assert any(
            str(v0["variant_id"]) in json.dumps(round2)
            or str(v1["variant_id"]) in json.dumps(round2)
            or str(v0["platform"]) in json.dumps(round2)
            for _ in (0,)
        )


# =============================================================================
# Group F: Hardened Generators — SVG v2, UTM, Exporters (F11, F12, F13) — 6 Tests
# =============================================================================


def test_t1_f01_svg_v2_four_templates_all_ratios_and_safe_zone() -> None:
    """F11: All 4 SVG templates × 3 sizes render distinct valid XML and support 9:16 safe zones."""
    templates = require_attr("generators.svg_renderer", "TEMPLATES")
    sizes = require_attr("generators.svg_renderer", "SIZES")
    render_svg = require_attr("generators.svg_renderer", "render_svg")

    assert set(ALL_SVG_TEMPLATES).issubset(set(templates))
    assert set(ALL_SVG_SIZES).issubset(set(sizes.keys()))

    square_outputs: set[str] = set()
    for tmpl in ALL_SVG_TEMPLATES:
        for size in ALL_SVG_SIZES:
            svg = render_svg(
                headline="Smart Desk Lamp",
                brand_name="Studio Test Store",
                cta="Shop Now",
                offer="20% OFF",
                subtext="Eye-care LED + 15W wireless charging",
                size=size,
                template=tmpl,
            )
            parse_svg_xml(svg)
            if size == "square":
                square_outputs.add(svg)

    assert len(square_outputs) == 4, "All 4 SVG templates must produce distinct visual markup"

    story_plain = render_svg(headline="Smart Desk Lamp", size="story", show_safe_zone=False)
    story_safe = render_svg(headline="Smart Desk Lamp", size="story", show_safe_zone=True)
    parse_svg_xml(story_plain)
    parse_svg_xml(story_safe)
    assert story_safe != story_plain


def test_t1_f02_svg_arabic_rtl_bidi_and_localized_campaign_svgs(
    arabic_brand_kit: Any,
    arabic_product_brief: Any,
) -> None:
    """F11/INV-4: Arabic SVGs render valid RTL XML with bidi isolation, localized CTA, and zero tone leak."""
    render_svg = require_attr("generators.svg_renderer", "render_svg")
    campaign_svgs = require_attr("generators.exporter", "campaign_svgs")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")

    direct_svg = render_svg(
        "مصباح مكتب ذكي",
        brand_name="متجر اختبار الإضاءة",
        cta="اطلب الآن",
        offer="خصم 15%",
    )
    root = parse_svg_xml(direct_svg)
    assert root.attrib.get("dir") == "rtl"
    assert 'unicode-bidi="plaintext"' in direct_svg

    ar_plan = run_campaign(arabic_brand_kit, arabic_product_brief, platforms=["meta_feed", "snapchat"])
    svgs = campaign_svgs(ar_plan)
    assert set(ALL_SVG_SIZES).issubset(set(svgs.keys()))
    for size in ALL_SVG_SIZES:
        svg_root = parse_svg_xml(svgs[size])
        assert svg_root.attrib.get("dir") == "rtl"
        assert "Shop Now" not in svgs[size]
        assert arabic_brand_kit.tone not in svgs[size]


def test_t1_f03_utm_builder_arabic_unique_slugs_utm_term_and_duplicate_params() -> None:
    """F12/INV-4: Unicode-safe slugify avoids Arabic collision; build_utm_url preserves duplicates and adds utm_term."""
    slugify = require_attr("generators.utm_builder", "slugify")
    build_utm_url = require_attr("generators.utm_builder", "build_utm_url")

    s1 = slugify("سيروم فيتامين سي")
    s2 = slugify("قهوة عربية مختصة")
    assert s1 and re.fullmatch(r"[a-z0-9-]+", s1)
    assert s2 and re.fullmatch(r"[a-z0-9-]+", s2)
    assert s1 != "campaign" and s2 != "campaign"
    assert s1 != s2
    assert slugify("سيروم فيتامين سي") == s1

    url = build_utm_url(
        "https://example.com/shop?tag=summer&tag=sale",
        source="google",
        medium="cpc",
        campaign="قهوة عربية مختصة",
        content="v1",
        term="arabic coffee",
    )
    parsed = urlparse(url)
    qsl = parse_qsl(parsed.query)
    qmap = dict(qsl)

    assert parsed.scheme == "https"
    assert ("tag", "summer") in qsl
    assert ("tag", "sale") in qsl
    assert qmap["utm_source"] == "google"
    assert qmap["utm_medium"] == "cpc"
    assert qmap["utm_campaign"] == s2
    assert qmap["utm_content"] == "v1"
    assert qmap["utm_term"] == "arabic coffee"


def test_t1_f04_dedicated_platform_csvs_utf8_bom_and_native_schemas(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F13/INV-4: All 5 platform CSV exporters emit UTF-8 BOM and separated platform-native schemas."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    meta_ads_csv = require_attr("generators.exporter", "meta_ads_csv")
    google_ads_csv = require_attr("generators.exporter", "google_ads_csv")
    tiktok_ads_csv = require_attr("generators.exporter", "tiktok_ads_csv")
    snapchat_ads_csv = require_attr("generators.exporter", "snapchat_ads_csv")
    x_ads_csv = require_attr("generators.exporter", "x_ads_csv")

    plan = run_campaign(brand_kit_factory(), product_brief_factory(), platforms=list(ALL_PLATFORMS))

    csv_map = {
        "meta": meta_ads_csv(plan),
        "google": google_ads_csv(plan),
        "tiktok": tiktok_ads_csv(plan),
        "snapchat": snapchat_ads_csv(plan),
        "x": x_ads_csv(plan),
    }

    for name, raw in csv_map.items():
        assert raw.startswith("\ufeff"), f"{name}_ads_csv must start with UTF-8 BOM"
        rows = list(csv.DictReader(io.StringIO(raw.lstrip("\ufeff"))))
        assert len(rows) >= 2, f"{name}_ads_csv expected >=2 bilingual rows, got {len(rows)}"

    # Meta CSV must not leak non-Meta platforms
    meta_body = csv_map["meta"].lower()
    for non_meta in ("tiktok", "snapchat", "google_search"):
        assert f"{non_meta}-" not in meta_body

    # Google CSV must contain RSA headline/description columns and utm_medium=cpc
    google_reader = csv.DictReader(io.StringIO(csv_map["google"].lstrip("\ufeff")))
    headers_lower = [h.lower() for h in (google_reader.fieldnames or [])]
    assert sum("headline" in h for h in headers_lower) >= 2
    assert sum("description" in h for h in headers_lower) >= 2
    assert "utm_medium=cpc" in csv_map["google"]


def test_t1_f05_export_zip_bundle_manifest_sha256_integrity(
    exports_dir: Path,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F13: export_zip_bytes and export_bundle_zip include all artifacts with valid manifest.json SHA-256 checksums."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    export_zip_bytes = require_attr("generators.exporter", "export_zip_bytes")
    export_bundle_zip = require_attr("generators.exporter", "export_bundle_zip")

    plan = run_campaign(brand_kit_factory(), product_brief_factory(), platforms=list(ALL_PLATFORMS))
    zip_bytes = export_zip_bytes(plan)
    names, checksums = verify_zip_manifest(zip_bytes)

    expected_files = {
        "manifest.json",
        "campaign.json",
        "playbook.md",
        "prompt_pack.md",
        "preview.html",
        "meta_ads.csv",
        "google_ads.csv",
        "tiktok_ads.csv",
        "snapchat_ads.csv",
        "x_ads.csv",
    }
    assert expected_files.issubset(set(names)), f"Missing ZIP members: {expected_files - set(names)}"
    assert any(n.endswith(".svg") for n in names)
    assert len(checksums) >= len(expected_files) - 1

    zip_path = export_bundle_zip(plan, exports_dir)
    assert zip_path.exists()
    assert zip_path.parent.resolve() == exports_dir.resolve()
    verify_zip_manifest(zip_path.read_bytes())


def test_t1_f06_preview_html_playbook_prompt_pack_and_sanitize_campaign_id(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """F13/INV-4: preview_html, playbook_markdown, prompt_pack, and sanitize_campaign_id satisfy v2 contracts."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    preview_html = require_attr("generators.exporter", "preview_html")
    playbook_markdown = require_attr("generators.exporter", "playbook_markdown")
    prompt_pack = require_attr("generators.exporter", "prompt_pack")
    sanitize_campaign_id = require_attr("generators.exporter", "sanitize_campaign_id")

    plan = run_campaign(brand_kit_factory(), product_brief_factory(), platforms=["meta_feed", "google_search"])

    html = preview_html(plan)
    assert "<html" in html.lower()
    assert "Smart Desk Lamp" in html
    assert "<svg" in html.lower() or "data:image/svg+xml" in html.lower()

    md = playbook_markdown(plan)
    assert "Smart Desk Lamp" in md
    assert has_arabic(md)

    prompts = prompt_pack(plan)
    assert isinstance(prompts, str) and len(prompts.strip()) > 30
    assert sanitize_campaign_id("camp_2026-01") == "camp_2026-01"


# =============================================================================
# Group G: FastAPI Web REST API, SSE Streaming & Bilingual RTL UI (F14, F15) — 6 Tests
# =============================================================================


def test_t1_g01_web_health_security_headers_and_bilingual_rtl_studio_ui(client: Any) -> None:
    """F14/F15/INV-4: /health reports DB status + security headers; / serves XSS-safe bilingual RTL UI."""
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body.get("status") == "ok"
    assert body.get("provider") == "mock"
    db_indicator = body.get("db", body.get("database", body.get("db_ok")))
    assert db_indicator in (True, "ok", "healthy", "connected")
    assert health.headers.get("x-content-type-options", "").lower() == "nosniff"
    assert health.headers.get("x-frame-options", "").upper() in ("DENY", "SAMEORIGIN")

    home = client.get("/")
    assert home.status_code == 200
    assert "text/html" in home.headers.get("content-type", "").lower()
    html = home.text
    assert "data-i18n" in html
    assert "rtl" in html.lower() or "العربية" in html
    assert "innerHTML = lastCampaign.svgs" not in html
    assert not re.search(r"svgGallery[^;\n]*innerHTML\s*=", html)


def test_t1_g02_web_brand_crud_unified_lifecycle(client: Any) -> None:
    """F14: Web Brand CRUD persists, lists, fetches, and deletes cleanly."""
    payload = {
        "brand_name": "Web Studio Brand",
        "tone": "modern and friendly",
        "target_audience": "online buyers",
        "forbidden_words": ["cheap"],
        "visual_style": "minimal studio",
        "language": "bilingual",
    }
    post_resp = client.post("/api/brand", json=payload)
    assert post_resp.status_code in (200, 201)

    list_resp = client.get("/api/brands")
    assert list_resp.status_code == 200
    brands = list_resp.json().get("brands", list_resp.json())
    assert any(b.get("brand_name") == "Web Studio Brand" for b in brands)

    get_resp = client.get("/api/brand/Web Studio Brand")
    assert get_resp.status_code == 200
    assert get_resp.json()["brand_name"] == "Web Studio Brand"

    del_resp = client.delete("/api/brand/Web Studio Brand")
    if del_resp.status_code == 405:
        del_resp = client.delete("/api/brands/Web Studio Brand")
    assert del_resp.status_code in (200, 204)

    after_get = client.get("/api/brand/Web Studio Brand")
    assert after_get.status_code == 404


def test_t1_g03_web_campaign_full_crud_audit_and_revise_lifecycle(client: Any) -> None:
    """F14: Web campaign create, list, show, audit, revise, and delete lifecycle."""
    payload = {
        "brand_name": "Studio Test Store",
        "product_name": "Smart Desk Lamp",
        "description": "Eye-care LED desk lamp with wireless charger",
        "price": 149.0,
        "currency": "SAR",
        "offer": "20% off",
        "primary_color": "#0F172A",
        "secondary_color": "#F59E0B",
        "accent_color": "#38BDF8",
        "language": "bilingual",
        "objective": "conversions",
        "budget": 2400.0,
        "platforms": ["meta_feed", "google_search", "x"],
        "landing_page_url": "https://example.com/smart-desk-lamp",
    }
    created = client.post("/api/campaigns/create", json=payload)
    assert created.status_code == 200, created.text
    plan = created.json()
    cid = plan["campaign_id"]
    assert len(plan["variants"]) == 6
    assert plan["critic"]["passed"] is True
    assert "svgs" in plan

    listed = client.get("/api/campaigns")
    assert listed.status_code == 200
    items = listed.json().get("campaigns", listed.json())
    assert any(c.get("campaign_id") == cid for c in items)

    fetched = client.get(f"/api/campaigns/{cid}")
    assert fetched.status_code == 200
    assert fetched.json()["campaign_id"] == cid

    audited = client.post(f"/api/campaigns/{cid}/audit")
    assert audited.status_code == 200
    audit_json = audited.json()
    assert "score" in audit_json and "passed" in audit_json and "blockers_count" in audit_json

    revised = client.post(f"/api/campaigns/{cid}/revise")
    assert revised.status_code == 200
    rev_json = revised.json()
    assert "variants" in rev_json or "critic" in rev_json

    deleted = client.delete(f"/api/campaigns/{cid}")
    assert deleted.status_code in (200, 204)
    assert client.get(f"/api/campaigns/{cid}").status_code == 404


def test_t1_g04_web_campaign_exports_csv_zip_and_svg_creative_endpoint(client: Any) -> None:
    """F14: Web download endpoints serve ZIP, 5 platform CSVs with Content-Disposition, and SVG creatives."""
    created = client.post(
        "/api/campaigns/create",
        json={
            "brand_name": "Export Test Brand",
            "product_name": "Smart Desk Lamp",
            "description": "LED desk lamp with wireless charger",
            "price": 149.0,
            "currency": "SAR",
            "language": "bilingual",
            "budget": 3000.0,
            "platforms": list(ALL_PLATFORMS),
            "landing_page_url": "https://example.com/lamp",
        },
    )
    assert created.status_code == 200, created.text
    cid = created.json()["campaign_id"]

    zip_resp = client.get(f"/api/campaigns/{cid}/export.zip")
    assert zip_resp.status_code == 200
    assert "zip" in zip_resp.headers.get("content-type", "").lower()
    assert "attachment" in zip_resp.headers.get("content-disposition", "").lower()
    names, _ = verify_zip_manifest(zip_resp.content)
    assert "preview.html" in names

    for route in ("meta.csv", "google.csv", "tiktok.csv", "snapchat.csv", "x.csv"):
        csv_resp = client.get(f"/api/campaigns/{cid}/{route}")
        assert csv_resp.status_code == 200, f"GET /api/campaigns/{cid}/{route} failed: {csv_resp.status_code}"
        assert "attachment" in csv_resp.headers.get("content-disposition", "").lower()
        text = csv_resp.content.decode("utf-8")
        assert text.startswith("\ufeff")
        rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
        assert len(rows) >= 2

    svg_resp = client.get(f"/api/campaigns/{cid}/creatives/square.svg")
    assert svg_resp.status_code == 200
    assert "image/svg+xml" in svg_resp.headers.get("content-type", "").lower()
    parse_svg_xml(svg_resp.text)


def test_t1_g05_web_campaign_sse_streaming_endpoint(client: Any) -> None:
    """F14: POST /api/campaigns/create/stream emits text/event-stream frames culminating in a campaign plan."""
    payload = {
        "brand_name": "Stream Test Store",
        "product_name": "Smart Desk Lamp",
        "description": "Eye-care LED desk lamp",
        "price": 149.0,
        "currency": "SAR",
        "language": "bilingual",
        "budget": 2400.0,
        "platforms": ["meta_feed", "google_search"],
        "landing_page_url": "https://example.com/lamp",
    }
    with client.stream("POST", "/api/campaigns/create/stream", json=payload) as resp:
        assert resp.status_code == 200
        assert resp.headers.get("content-type", "").lower().startswith("text/event-stream")
        body = "".join(resp.iter_text())

    events = parse_sse_events(body)
    assert len(events) >= 2
    json_payloads = [e["json"] for e in events if isinstance(e["json"], dict)]
    assert any("campaign_id" in p and "variants" in p for p in json_payloads), (
        f"Expected completion SSE event with campaign_id & variants; got events={events}"
    )


def test_t1_g06_web_optimize_upload_and_optional_api_key_auth(
    client: Any,
    make_client: Callable[..., Any],
    shipped_fixtures: dict[str, Any],
) -> None:
    """F14: /api/optimize processes shipped sample_metrics.csv cleanly; optional ADFORGE_API_KEY accepts both headers."""
    created = client.post(
        "/api/campaigns/create",
        json={
            "brand_name": "Opt Web Brand",
            "product_name": "Smart Desk Lamp",
            "description": "Eye-care LED lamp",
            "price": 149.0,
            "currency": "SAR",
            "platforms": ["meta_feed", "tiktok"],
            "landing_page_url": "https://example.com/lamp",
        },
    )
    assert created.status_code == 200
    cid = created.json()["campaign_id"]

    csv_bytes = shipped_fixtures["sample_metrics_path"].read_bytes()
    opt_resp = client.post(
        "/api/optimize",
        data={"campaign_id": cid},
        files={"file": ("sample_metrics.csv", csv_bytes, "text/csv")},
    )
    assert opt_resp.status_code == 200, opt_resp.text
    opt_json = opt_resp.json()
    assert len(opt_json["metrics"]) == 5
    assert "summary" in opt_json
    assert "budget_reallocation" in opt_json
    assert len(opt_json["round2_variants"]) >= 1

    auth_client = make_client(api_key="e2e-secret-token")
    assert auth_client.get("/health").status_code == 200
    assert auth_client.get("/api/campaigns", headers={"X-API-Key": "e2e-secret-token"}).status_code == 200
    assert (
        auth_client.get("/api/campaigns", headers={"Authorization": "Bearer e2e-secret-token"}).status_code == 200
    )


# =============================================================================
# Group H: Unified Typer/Rich CLI (F16) — 6 Tests
# =============================================================================


def test_t1_h01_cli_brand_unified_crud_import_and_init_brand_alias(
    cli_invoke: Callable[..., Any],
    shipped_fixtures: dict[str, Any],
) -> None:
    """F16/INV-6: CLI brand save/list/show/import/delete and init-brand alias share unified storage."""
    r1 = cli_invoke(["brand", "save", "CLI Brand One", "--tone", "crisp"])
    assert r1.exit_code == 0, r1.output

    r2 = cli_invoke(
        ["init-brand", "--name", "CLI Brand Two", "--colors", "#111827,#F59E0B,#2563EB", "--lang", "bilingual"]
    )
    assert r2.exit_code == 0, r2.output

    r_list = cli_invoke(["brand", "list", "--json"])
    if r_list.exit_code != 0:
        r_list = cli_invoke(["brand", "list"])
    assert r_list.exit_code == 0, r_list.output
    assert "CLI Brand One" in r_list.output
    assert "CLI Brand Two" in r_list.output

    r_show = cli_invoke(["brand", "show", "CLI Brand One", "--json"])
    if r_show.exit_code != 0:
        r_show = cli_invoke(["brand", "show", "CLI Brand One"])
    assert r_show.exit_code == 0, r_show.output
    assert "CLI Brand One" in r_show.output

    r_import = cli_invoke(["brand", "import", str(shipped_fixtures["example_brand_kit_path"])])
    assert r_import.exit_code == 0, r_import.output

    r_del = cli_invoke(["brand", "delete", "CLI Brand One"])
    assert r_del.exit_code == 0, r_del.output

    r_list_after = cli_invoke(["brand", "list"])
    assert r_list_after.exit_code == 0
    assert "CLI Brand One" not in r_list_after.output


def test_t1_h02_cli_create_with_brief_optional_product_and_provider_wiring(
    cli_invoke: Callable[..., Any],
    shipped_fixtures: dict[str, Any],
) -> None:
    """F16: CLI create accepts --brief without --product, preserves brief budget, and wires --provider."""
    res = cli_invoke(
        [
            "create",
            "--brief",
            str(shipped_fixtures["product_brief_path"]),
            "--provider",
            "mock",
            "--platforms",
            "meta_feed,google_search,x",
            "--json",
        ]
    )
    assert res.exit_code == 0, res.output
    data = parse_cli_json(res.stdout)
    assert data["campaign_id"]
    assert data["provider"] == "mock"
    assert float(data["product"]["monthly_budget"]) == pytest.approx(1500.0)
    assert len(data["variants"]) == 6
    assert data["critic"]["passed"] is True


def test_t1_h03_cli_campaigns_list_show_and_delete(cli_invoke: Callable[..., Any]) -> None:
    """F16: CLI campaigns list, show, and delete manage persisted campaigns cleanly."""
    created = cli_invoke(["create", "--product", "CLI Desk Lamp", "--json"])
    assert created.exit_code == 0, created.output
    cid = parse_cli_json(created.stdout)["campaign_id"]

    listed = cli_invoke(["campaigns", "list", "--json"])
    assert listed.exit_code == 0, listed.output
    assert cid in listed.stdout

    shown = cli_invoke(["campaigns", "show", cid, "--json"])
    assert shown.exit_code == 0, shown.output
    assert parse_cli_json(shown.stdout)["campaign_id"] == cid

    deleted = cli_invoke(["campaigns", "delete", cid])
    assert deleted.exit_code == 0, deleted.output

    listed_after = cli_invoke(["campaigns", "list", "--json"])
    assert listed_after.exit_code == 0, listed_after.output
    assert cid not in listed_after.stdout


def test_t1_h04_cli_export_zip_and_platform_formats(
    cli_invoke: Callable[..., Any],
    exports_dir: Path,
) -> None:
    """F16: CLI export outputs valid zip, meta-csv, google-csv, and json artifacts inside target directory."""
    created = cli_invoke(
        ["create", "--product", "CLI Export Lamp", "--platforms", "meta_feed,google_search", "--json"]
    )
    assert created.exit_code == 0, created.output
    cid = parse_cli_json(created.stdout)["campaign_id"]

    for fmt in ("zip", "meta-csv", "google-csv", "json"):
        sub_dir = exports_dir / fmt
        sub_dir.mkdir(parents=True, exist_ok=True)
        res = cli_invoke(["export", "--campaign", cid, "--format", fmt, "--out", str(sub_dir)])
        assert res.exit_code == 0, f"CLI export --format {fmt} failed: {res.output}"
        files = [p for p in sub_dir.rglob("*") if p.is_file()]
        assert len(files) >= 1, f"No files created for export --format {fmt}"

        if fmt == "zip":
            zips = [p for p in files if p.suffix == ".zip"]
            assert zips
            with zipfile.ZipFile(zips[0], "r") as zf:
                assert "campaign.json" in zf.namelist()
        elif fmt.endswith("-csv"):
            csvs = [p for p in files if p.suffix == ".csv"]
            assert csvs
            content = csvs[0].read_text(encoding="utf-8-sig")
            assert len(list(csv.reader(io.StringIO(content)))) >= 2
        elif fmt == "json":
            jsons = [p for p in files if p.suffix == ".json"]
            assert jsons
            assert json.loads(jsons[0].read_text(encoding="utf-8"))["campaign_id"] == cid


def test_t1_h05_cli_iterate_closed_loop_persists_optimization(
    cli_invoke: Callable[..., Any],
    db_path: Path,
    shipped_fixtures: dict[str, Any],
) -> None:
    """F16: CLI iterate runs closed-loop optimization and persists the round in CampaignStore."""
    store_cls = require_attr("storage.db", "CampaignStore")
    created = cli_invoke(["create", "--product", "CLI Iterate Lamp", "--json"])
    assert created.exit_code == 0, created.output
    cid = parse_cli_json(created.stdout)["campaign_id"]

    iterated = cli_invoke(
        [
            "iterate",
            "--campaign",
            cid,
            "--metrics",
            str(shipped_fixtures["sample_metrics_path"]),
            "--json",
        ]
    )
    assert iterated.exit_code == 0, iterated.output
    data = parse_cli_json(iterated.stdout)
    assert data["summary"]["variants"] == 5
    assert len(data["budget_reallocation"]) == 5
    assert len(data["round2_variants"]) >= 1
    assert len(store_cls(db_path).get_optimizations(cid)) >= 1


def test_t1_h06_cli_audit_render_svg_doctor_and_legacy_run(
    cli_invoke: Callable[..., Any],
    tmp_path: Path,
) -> None:
    """F16/INV-6: CLI doctor, render-svg (Arabic RTL), audit, and legacy run commands succeed."""
    doc = cli_invoke(["doctor"])
    assert doc.exit_code == 0, doc.output
    assert "mock" in doc.output.lower()

    svg_dir = tmp_path / "cli_svgs"
    svg_dir.mkdir(parents=True, exist_ok=True)
    svg_res = cli_invoke(["render-svg", "--headline", "مصباح مكتب ذكي", "--out", str(svg_dir)])
    assert svg_res.exit_code == 0, svg_res.output
    svg_files = list(svg_dir.rglob("*.svg"))
    if svg_files:
        svg_text = svg_files[0].read_text(encoding="utf-8")
    else:
        svg_text = svg_res.stdout
    root = parse_svg_xml(svg_text)
    assert root.attrib.get("dir") == "rtl"

    created = cli_invoke(["create", "--product", "CLI Audit Lamp", "--json"])
    assert created.exit_code == 0, created.output
    cid = parse_cli_json(created.stdout)["campaign_id"]

    audit_res = cli_invoke(["audit", "--campaign", cid, "--json"])
    if audit_res.exit_code != 0:
        audit_res = cli_invoke(["audit", "--campaign", cid])
    assert audit_res.exit_code == 0, audit_res.output
    assert "score" in audit_res.output.lower() or "pass" in audit_res.output.lower()

    run_res = cli_invoke(["run", "Smart Desk Lamp", "--price", "149", "--description", "Eye-care LED lamp"])
    assert run_res.exit_code == 0, run_res.output
    run_data = parse_cli_json(run_res.stdout)
    for key in ("analysis", "campaign", "critique", "final"):
        assert key in run_data


# =============================================================================
# Group I: Fixed & Complete MCP Server + Resources (F17) — 5 Tests
# =============================================================================


def test_t1_i01_mcp_export_campaign_bundle_regression_fix_and_legacy_tools(
    mcp_call: Callable[..., Any],
    outputs_dir: Path,
) -> None:
    """F17/INV-6: MCP export_campaign_bundle no longer crashes and legacy tools return valid structured dicts."""
    analysis = mcp_call(
        "analyze_product_tool",
        product_name="Electric Gooseneck Kettle",
        description="Precision temperature control kettle for pour-over coffee",
        price=120.0,
    )
    assert isinstance(analysis, dict) and analysis.get("product_name") == "Electric Gooseneck Kettle"

    camp = mcp_call(
        "generate_campaign_tool",
        product_name="Electric Gooseneck Kettle",
        description="Precision temperature control kettle for pour-over coffee",
        price=120.0,
    )
    assert isinstance(camp, dict) and "seo" in camp and "ads" in camp

    agent_res = mcp_call(
        "run_agent_tool",
        product_name="Electric Gooseneck Kettle",
        description="Precision temperature control kettle for pour-over coffee",
        price=120.0,
    )
    assert isinstance(agent_res, dict) and "final" in agent_res and "critique" in agent_res

    exported = mcp_call(
        "export_campaign_bundle",
        product_name="Electric Gooseneck Kettle",
        description="Precision temperature control kettle for pour-over coffee",
        price=120.0,
    )
    assert isinstance(exported, dict)
    assert exported.get("slug")
    md_path = Path(exported["markdown_path"])
    json_path = Path(exported["json_path"])
    assert md_path.exists()
    assert json_path.exists()
    assert outputs_dir.resolve() in md_path.resolve().parents


def test_t1_i02_mcp_brand_crud_unified_and_db_isolated(
    mcp_call: Callable[..., Any],
    db_path: Path,
) -> None:
    """F17: MCP brand tools operate on the isolated unified SQLite database."""
    store_cls = require_attr("storage.db", "CampaignStore")

    saved = mcp_call(
        "save_brand_profile",
        brand_name="MCP Unified Brand",
        tone="warm modern",
        target_audience="GCC buyers",
        forbidden_words=["cheap", "معجزة"],
        visual_style="minimal studio",
        language="bilingual",
    )
    assert isinstance(saved, dict)

    fetched = mcp_call("get_brand_profile", brand_name="MCP Unified Brand")
    assert fetched.get("brand_name") == "MCP Unified Brand"

    listed = mcp_call("list_brands")
    brands_items = listed.get("brands", listed) if isinstance(listed, dict) else listed
    assert any(b.get("brand_name") == "MCP Unified Brand" for b in brands_items)
    assert store_cls(db_path).get_brand("MCP Unified Brand") is not None

    deleted = mcp_call("delete_brand", brand_name="MCP Unified Brand")
    assert deleted
    after = mcp_call("get_brand_profile", brand_name="MCP Unified Brand")
    assert after is None or after.get("error") or after.get("found") is False


def test_t1_i03_mcp_campaign_generate_list_get_and_delete(mcp_call: Callable[..., Any]) -> None:
    """F17: MCP campaign tools generate, list, retrieve, and delete campaigns cleanly."""
    plan = mcp_call(
        "generate_campaign",
        brand_name="MCP Studio Store",
        product_name="Smart Desk Lamp",
        budget=2500.0,
        language="bilingual",
        platforms=["meta_feed", "google_search", "x"],
    )
    cid = plan["campaign_id"]
    assert len(plan["variants"]) == 6
    assert plan["critic"]["passed"] is True

    listed = mcp_call("list_campaigns")
    camp_items = listed.get("campaigns", listed) if isinstance(listed, dict) else listed
    assert any(c.get("campaign_id") == cid for c in camp_items)

    fetched = mcp_call("get_campaign", campaign_id=cid)
    assert fetched["campaign_id"] == cid

    deleted = mcp_call("delete_campaign", campaign_id=cid)
    assert deleted
    after = mcp_call("get_campaign", campaign_id=cid)
    assert after is None or after.get("error") or after.get("found") is False


def test_t1_i04_mcp_audit_revise_svg_and_optimize_with_campaign_persistence(
    mcp_call: Callable[..., Any],
    db_path: Path,
    shipped_fixtures: dict[str, Any],
) -> None:
    """F17: MCP audit_ad_copy, revise_ad_copy, render_svg_creatives, and linked optimize_campaign_metrics."""
    store_cls = require_attr("storage.db", "CampaignStore")

    bad_variant = {
        "variant_id": "mcp-bad-1",
        "platform": "google_search",
        "language": "en",
        "hook": "miracle cure",
        "primary_text": "Guaranteed results for every room",
        "headline": "Too long headline " * 3,
        "description": "Desk lamp",
        "cta": "",
        "utm_url": "https://example.com/lamp?utm_medium=cpc",
    }
    audit_res = mcp_call("audit_ad_copy", variants=[bad_variant])
    assert audit_res["passed"] is False
    assert audit_res["blockers_count"] >= 1

    rev_res = mcp_call("revise_ad_copy", variants=[bad_variant])
    revised_list = rev_res["variants"] if isinstance(rev_res, dict) and "variants" in rev_res else rev_res
    assert isinstance(revised_list, list) and len(revised_list) == 1
    re_audit = mcp_call("audit_ad_copy", variants=revised_list)
    assert re_audit["passed"] is True
    assert re_audit["blockers_count"] == 0

    svgs = mcp_call("render_svg_creatives", headline="مصباح مكتب ذكي", cta="اطلب الآن")
    for size in ALL_SVG_SIZES:
        assert size in svgs
        root = parse_svg_xml(svgs[size])
        assert root.attrib.get("dir") == "rtl"

    plan = mcp_call(
        "generate_campaign",
        brand_name="MCP Opt Brand",
        product_name="Smart Desk Lamp",
        platforms=["meta_feed", "tiktok"],
    )
    cid = plan["campaign_id"]

    opt = mcp_call(
        "optimize_campaign_metrics",
        metrics_csv=shipped_fixtures["sample_metrics_text"],
        campaign_id=cid,
    )
    assert len(opt["metrics"]) == 5
    assert opt["summary"]["variants"] == 5
    assert len(opt["round2_variants"]) >= 1
    assert len(store_cls(db_path).get_optimizations(cid)) >= 1


async def test_t1_i05_mcp_fastmcp_registry_and_resources(
    mcp_module: Any,
    mcp_call: Callable[..., Any],
) -> None:
    """F17: FastMCP exposes required tools and adforge://brands + adforge://campaigns resources."""
    mcp_call(
        "save_brand_profile",
        brand_name="MCP Resource Brand",
        tone="clean",
        target_audience="shoppers",
        forbidden_words=["cheap"],
        visual_style="studio",
        language="bilingual",
    )
    plan = mcp_call(
        "generate_campaign",
        brand_name="MCP Resource Brand",
        product_name="Resource Test Lamp",
        platforms=["meta_feed"],
    )
    cid = plan["campaign_id"]

    mcp = mcp_module.mcp
    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    required_tools = {
        "save_brand_profile",
        "get_brand_profile",
        "export_campaign_bundle",
        "generate_campaign",
        "audit_ad_copy",
        "revise_ad_copy",
        "render_svg_creatives",
        "optimize_campaign_metrics",
        "list_brands",
        "list_campaigns",
        "get_campaign",
        "delete_campaign",
    }
    assert required_tools.issubset(tool_names), f"Missing MCP tools: {required_tools - tool_names}"

    resources = await mcp.list_resources()
    resource_uris = {str(r.uri) for r in resources}
    assert "adforge://brands" in resource_uris
    assert "adforge://campaigns" in resource_uris

    brands_raw = _extract_resource_text(await mcp.read_resource("adforge://brands"))
    campaigns_raw = _extract_resource_text(await mcp.read_resource("adforge://campaigns"))
    assert "MCP Resource Brand" in brands_raw
    assert cid in campaigns_raw
    json.loads(brands_raw)
    json.loads(campaigns_raw)


# =============================================================================
# Group J: Upgraded Legacy Agent/Tools & Packaging/Docs/Templates (F10, F18, F19) — 6 Tests
# =============================================================================


def test_t1_j01_product_analyzer_word_boundaries_categories_arabic_and_zero_price() -> None:
    """F10/INV-4: analyze_product uses word-boundary categories, preserves price=0, intact hyphens, and Arabic pain points."""
    analyze_product = require_attr("tools.product_analyzer", "analyze_product")

    r1 = analyze_product("Education Course Catalog", description="", price=0)
    assert r1["category"].lower() != "pet supplies"
    assert r1["features"] == []
    assert r1["price"] == 0

    r2 = analyze_product(
        "Fragrance-Free Facial Cleanser",
        description="Gentle fragrance-free daily wash; dermatologist tested",
        price=65.0,
    )
    features_joined = " | ".join(r2.get("features", [])).lower()
    assert "fragrance-free" in features_joined
    ar_pain = r2.get("customer_pain_points_ar") or []
    all_pain = list(r2.get("customer_pain_points", [])) + list(ar_pain)
    assert any(has_arabic(str(p)) for p in all_pain), "Expected Arabic customer pain points in product analysis"


def test_t1_j02_legacy_campaign_generator_clean_copy_currency_and_full_scrub() -> None:
    """F10/INV-4: Legacy campaign_generator drops 'Tone:' leak, honors currency (no 'دولار' for SAR), and scrubs forbidden words."""
    generate_campaign = require_attr("tools.campaign_generator", "generate_campaign")
    brand_profile_cls = require_attr("tools.brand_memory", "BrandProfile")

    analysis = {
        "product_name": "CHEAP Glow Serum معجزة",
        "category": "skincare",
        "price": 120.0,
        "currency": "SAR",
        "features": ["hydrating formula", "lightweight texture"],
        "customer_pain_points": ["dull skin"],
    }
    brand = brand_profile_cls(
        brand_name="Pure Care",
        tone="warm luxury",
        target_audience="skincare shoppers",
        forbidden_words=["cheap", "معجزة"],
        visual_style="clean",
        language="bilingual",
    )

    camp = generate_campaign(analysis, brand)
    assert "Tone:" not in camp["seo"].get("description_en", "")
    assert "دولار" not in camp["seo"].get("description_ar", "")

    serialized = json.dumps(
        {"seo": camp["seo"], "ads": camp["ads"], "video_scripts": camp["video_scripts"]},
        ensure_ascii=False,
    )
    assert "cheap" not in serialized.lower()
    assert "معجزة" not in serialized


def test_t1_j03_legacy_adforge_agent_e2e_compliance_revision_and_arabic_slug_export(
    outputs_dir: Path,
) -> None:
    """F10/INV-4/INV-6: AdForgeAgent enforces unified compliance, auto-revises Arabic copy, and exports unique Arabic slug."""
    agent_cls = require_attr("agent.engine", "AdForgeAgent")
    agent = agent_cls()

    result = agent.run(
        product_name="سيروم فيتامين سي للوجه",
        description="سيروم طبيعي معجزة لتفتيح البشرة",
        brand_profile={"brand_name": "نقاء", "forbidden_words": ["معجزة"]},
        export=True,
        output_dir=outputs_dir,
    )

    for key in ("product_name", "brand", "provider", "plan", "logs", "analysis", "campaign", "critique", "final", "export"):
        assert key in result, f"AdForgeAgent.run() missing backward-compat key '{key}'"

    assert result["critique"]["passed"] is True
    assert "معجزة" not in json.dumps(result["campaign"], ensure_ascii=False)
    export_info = result["export"]
    assert export_info["slug"] and export_info["slug"] != "campaign"
    assert Path(export_info["markdown_path"]).exists()
    assert Path(export_info["json_path"]).exists()
    assert outputs_dir.resolve() in Path(export_info["markdown_path"]).resolve().parents


def test_t1_j04_packaging_docker_and_env_example_contracts() -> None:
    """F18/INV-3: Packaging metadata, .dockerignore, non-root Dockerfile with HEALTHCHECK, and secret-free .env.example."""
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject.get("project", {}).get("scripts", {})
    assert "adforge" in scripts and "adforge-mcp" in scripts

    setuptools_cfg = pyproject.get("tool", {}).get("setuptools", {})
    py_modules = set(setuptools_cfg.get("py-modules", []))
    assert {"cli", "config", "mcp_server"}.issubset(py_modules)
    package_data = setuptools_cfg.get("package-data", {})
    assert package_data and "index.html" in json.dumps(package_data)

    dockerignore = REPO_ROOT / ".dockerignore"
    assert dockerignore.exists(), ".dockerignore must exist"
    di_text = dockerignore.read_text(encoding="utf-8")
    for pattern in (".git", ".env", ".venv"):
        assert pattern in di_text

    dockerfile_text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^\s*USER\s+(?!root\b)\S+", dockerfile_text, re.MULTILINE), "Dockerfile must define a non-root USER"
    assert "HEALTHCHECK" in dockerfile_text

    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "ADFORGE_DB_PATH" in env_example
    assert "sk-ant-" not in env_example
    assert "sk-proj-" not in env_example


def test_t1_j05_shipped_templates_placeholder_invariant_and_sync(
    shipped_fixtures: dict[str, Any],
) -> None:
    """F19/INV-2/INV-7: Shipped bilingual templates stay synced, placeholder-only, and schema-parsable."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    product_brief_cls = require_attr("models.schemas", "ProductBrief")

    root_data = json.loads(shipped_fixtures["root_brand_kit_path"].read_text(encoding="utf-8"))
    example_data = json.loads(shipped_fixtures["example_brand_kit_path"].read_text(encoding="utf-8"))
    assert root_data == example_data

    root_raw = json.dumps(root_data, ensure_ascii=False)
    assert "(اسم متجرك)" in root_raw
    assert "(Your Store Name)" in root_raw
    kit = brand_kit_cls.from_template_dict(example_data)
    assert kit.brand_name

    brief_data = json.loads(shipped_fixtures["product_brief_path"].read_text(encoding="utf-8"))
    brief_raw = json.dumps(brief_data, ensure_ascii=False)
    assert "(اسم منتجك)" in brief_raw
    assert "(Your Product Name)" in brief_raw
    brief = product_brief_cls(**brief_data)
    assert brief.product_name


def test_t1_j06_docs_sync_and_comprehensive_arabic_development_proposals() -> None:
    """F19/INV-7: AGENTS.md and CLAUDE.md stay synced; DEVELOPMENT_PROPOSALS_AR.md & README.md meet bilingual contracts."""
    agents_lines = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8").splitlines()
    claude_lines = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
    assert len(agents_lines) > 5
    assert agents_lines[1:] == claude_lines[1:], "AGENTS.md and CLAUDE.md body lines must remain synchronized"

    proposals_path = REPO_ROOT / "DEVELOPMENT_PROPOSALS_AR.md"
    assert proposals_path.exists(), "DEVELOPMENT_PROPOSALS_AR.md must exist"
    proposals = proposals_path.read_text(encoding="utf-8")
    arabic_chars = re.findall(r"[\u0600-\u06FF]", proposals)
    assert len(arabic_chars) >= 500, f"Expected >=500 Arabic chars in DEVELOPMENT_PROPOSALS_AR.md, got {len(arabic_chars)}"
    proposals_lower = proposals.lower()
    for token in ("v1", "v2", "v3"):
        assert token in proposals_lower, f"DEVELOPMENT_PROPOSALS_AR.md missing horizon '{token}'"
    assert any(k in proposals for k in ("الأثر", "الجهد", "Impact", "Effort"))
    assert any(k in proposals for k in ("مؤشرات", "KPI", "KPIs"))
    assert any(k in proposals for k in ("المخاطر", "Risk", "مخاطر"))

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "العربية" in readme
    assert "/api/campaigns" in readme
    assert "adforge" in readme.lower()
    assert "mcp" in readme.lower()
