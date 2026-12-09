"""Unit tests for M2: compliance engine, Critic hard gate, Strategist, Creative, and Orchestrator."""
from __future__ import annotations

import asyncio

import pytest

from agents.compliance import (
    PLATFORM_SPECS,
    contains_phrase,
    normalize_arabic,
    scrub_prohibited,
    smart_truncate,
)
from agents.creative import PLATFORMS, generate_variants
from agents.critic import audit_variants, revise_variants
from agents.optimizer import optimize_csv_text
from agents.orchestrator import arun_campaign, run_campaign
from agents.strategist import build_strategy
from models.schemas import AdVariant, BrandKit, ProductBrief
from storage.db import CampaignStore
from tools.product_analyzer import analyze_product


def test_arabic_normalization_and_phrase_matching():
    assert normalize_arabic("إِشْـرَاقَةٌ ١٠٠٪") == "اشراقه 100%"
    # Word-boundary prevents substring false positives like "cure" in "secure" or "manicure"
    assert contains_phrase("Our secure checkout protects every manicure kit", "cure") is False
    assert contains_phrase("This serum is a miracle cure!", "cure") is True
    # Arabic diacritics, tatweel, alef, and ta-marbuta normalization
    assert contains_phrase("هذا المنتج يُعَالِـج البشرة فورًا", "يعالج") is True
    assert contains_phrase("نتائج مَضْمُونَة 100%", "نتائج مضمونة") is True
    assert contains_phrase("فَعّال ١٠٠%", "فعّال 100%") is True


def test_scrub_prohibited_and_smart_truncate():
    cleaned = scrub_prohibited("Try our miracle cure for secure skin", ["miracle", "cure"])
    assert "miracle" not in cleaned.lower()
    assert "cure" not in cleaned.lower().split()
    assert "secure" in cleaned.lower()

    ar_cleaned = scrub_prohibited("سيروم يُعَالِـج البشرة بنعومة", ["يعالج"])
    assert "يعالج" not in normalize_arabic(ar_cleaned)
    assert "سيروم" in ar_cleaned

    truncated = smart_truncate("Discover the ultimate wireless charger today", 25)
    assert len(truncated) <= 25
    assert not truncated.endswith("charg")


def test_critic_zero_blocker_hard_gate_and_safe_revision():
    # 10 variants where 9 are spotless and 1 has a single prohibited claim -> score could be high,
    # but zero-blocker hard gate MUST fail audit.
    clean_variants = [
        AdVariant(
            variant_id=f"ok-{i}",
            platform="meta_feed",
            language="en",
            hook="Upgrade your routine",
            headline="Discover Glow Serum",
            primary_text="Thoughtfully crafted skincare for everyday radiance.",
            description="Shop now with fast delivery.",
            cta="Shop Now",
        )
        for i in range(9)
    ]
    bad = AdVariant(
        variant_id="bad-1",
        platform="google_search",
        language="en",
        hook="miracle cure",
        headline="Guaranteed Results!",
        primary_text="100% effective miracle cure",
        description="miracle cure",
        cta="",
    )
    report = audit_variants(clean_variants + [bad], BrandKit())
    assert report.blockers_count >= 1
    assert report.passed is False
    assert report.issues
    assert "policy_compliance" in report.rubric

    revised = revise_variants([bad], BrandKit(), report=report, product=ProductBrief(product_name="Glow Serum"))
    after = audit_variants(revised, BrandKit())
    assert after.passed is True
    assert after.blockers_count == 0
    # Ensure banned claim was NEVER restored when entire field was banned
    rv = revised[0]
    assert "miracle" not in f"{rv.hook} {rv.headline} {rv.primary_text} {rv.description}".lower()
    assert "!" not in rv.headline
    assert rv.cta


def test_strategist_objective_driven_splits_and_learning_phase():
    brand = BrandKit(brand_name="Noor Studio", languages="bilingual")
    p_conv = ProductBrief(product_name="Glow Serum", objective="conversions", monthly_budget=3000)
    p_aware = ProductBrief(product_name="Glow Serum", objective="awareness", monthly_budget=600)
    p_traf = ProductBrief(product_name="Glow Serum", objective="traffic", monthly_budget=1500)

    s_conv = build_strategy(brand, p_conv, platforms=PLATFORMS)
    s_aware = build_strategy(brand, p_aware, platforms=PLATFORMS)
    s_traf = build_strategy(brand, p_traf, platforms=PLATFORMS)

    assert s_aware["funnel_budget_split"]["TOF"]["percent"] > s_traf["funnel_budget_split"]["TOF"]["percent"]
    assert s_traf["funnel_budget_split"]["TOF"]["percent"] > s_conv["funnel_budget_split"]["TOF"]["percent"]
    assert s_conv["funnel_budget_split"]["BOF"]["percent"] > s_aware["funnel_budget_split"]["BOF"]["percent"]
    assert len(s_conv["personas"]) == 3
    assert len(s_conv["angles"]) == 4
    assert len(s_conv["platform_budget_split"]) == 6
    assert any(not pb["learning_phase_ok"] and pb["warning"] for pb in s_aware["platform_budget_split"])
    assert s_conv["projected_kpis"]["estimated_impressions"] > 0


def test_creative_six_platforms_and_google_rsa():
    brand = BrandKit(brand_name="Noor", brand_name_ar="نور", languages="bilingual")
    product = ProductBrief(
        product_name="Cloud CRM",
        landing_page_url="https://example.com/crm?ref=a&ref=b",
        offer="Save 20% annually",
    )
    strategy = build_strategy(brand, product, platforms=PLATFORMS)
    variants = generate_variants(
        brand,
        product,
        platforms=["google_search", "x", "meta_reels"],
        strategy=strategy,
        variants_per_platform=2,
    )
    # 3 platforms * 2 languages * 2 variants_per_platform = 12
    assert len(variants) == 12
    google_vars = [v for v in variants if v.platform == "google_search"]
    assert all("utm_medium=cpc" in v.utm_url for v in google_vars)
    assert all("ref=a" in v.utm_url and "ref=b" in v.utm_url for v in google_vars)
    assert all(len(v.headlines) >= 3 for v in google_vars)
    assert all("!" not in v.headline and all("!" not in h for h in v.headlines) for v in google_vars)
    assert all(v.video_storyboard_beats == [] for v in google_vars)
    assert all(v.media_prompt["video_prompt"] is None for v in google_vars)

    reels_vars = [v for v in variants if v.platform == "meta_reels"]
    assert all(len(v.video_storyboard_beats) >= 3 for v in reels_vars)
    assert all(v.media_prompt["video_prompt"]["aspect_ratio"] == "9:16" for v in reels_vars)

    x_vars = [v for v in variants if v.platform == "x"]
    assert all(len(v.primary_text) <= PLATFORM_SPECS["x"]["limits"]["primary_text"] for v in x_vars)


def test_orchestrator_sync_async_event_hook_and_empty_initial_variants(tmp_path):
    store = CampaignStore(tmp_path / "orch.db")
    events: list[dict] = []
    # Empty list initial_variants MUST NOT regenerate variants (fixes falsy `or` bug)
    empty_plan = run_campaign(BrandKit(), ProductBrief(), initial_variants=[], event_hook=events.append)
    assert empty_plan["variants"] == []
    assert any(e["agent"] == "strategist" for e in events)
    assert empty_plan["schema_version"] == "2.0"

    async_events: list[dict] = []

    async def _run():
        return await arun_campaign(
            BrandKit(),
            ProductBrief(product_name="Vitamin C Serum"),
            platforms=["meta_feed", "x"],
            store=store,
            event_hook=async_events.append,
        )

    plan = asyncio.run(_run())
    assert len(plan["variants"]) == 4
    assert plan["critic"]["passed"] is True
    assert store.get_campaign(plan["campaign_id"]) is not None
    assert len(async_events) >= 4


def test_product_analyzer_word_boundaries_and_arabic():
    # "boil" should NOT match "oil" -> skincare, "category" should NOT match "cat" -> pet supplies
    res = analyze_product("Category Boiler", description="boil water cleanly", currency="SAR")
    assert res["category"] != "beauty & skincare"
    assert res["category"] != "pet supplies"
    assert res["currency"] == "SAR"
    assert res["customer_pain_points_ar"]

    saas = analyze_product("Acme Workflow SaaS", description="Cloud CRM dashboard with automation")
    assert saas["category"] == "saas & software"


def test_optimizer_lfi_free_text_and_campaign_linked_round2():
    # Path-like input must NEVER be read by optimize_csv_text
    with pytest.raises(ValueError):
        optimize_csv_text("/etc/passwd")
    # >255-char CSV string without crashing with OSError
    long_csv = (
        "\ufeffad_id,channel,impr,link_clicks,amount_spent,purchases,conversion_value\n"
        "v-win,meta_feed,\"12,000\",360,$100.00,25,\"$750.00\"\n"
        "v-fat,tiktok,25000,120,SAR 200,2,SAR 120\n"
        "v-low,snapchat,120,4,10,0,0\n"
    )
    plan = run_campaign(BrandKit(brand_name="TestCo", forbidden_claims=["miracle"]), ProductBrief(product_name="Serum"))
    result = optimize_csv_text(long_csv, campaign_plan=plan)
    assert result["summary"]["variants"] == 3
    assert result["summary"]["winners"] == 1
    assert result["summary"]["fatigued"] == 1
    assert result["summary"]["learning"] == 1
    assert result["summary"]["blended_roas"] > 0
    assert len(result["budget_reallocation"]) == 3
    assert result["round2_critic"]["passed"] is True
    assert result["round2_variants"]
