import json

import pytest

from tools.brand_memory import BrandProfile
from tools.campaign_generator import generate_campaign
from tools.export_bundle import export_bundle
from tools.product_analyzer import analyze_product


def test_product_analyzer_structure():
    analysis = analyze_product(
        "Vitamin C Glow Serum",
        description="Brightening serum for sensitive skin. Lightweight and fragrance-free.",
        price=39,
    )
    assert analysis["category"] == "beauty & skincare"
    assert analysis["positioning"]
    assert len(analysis["usp"]) >= 3
    assert len(analysis["pricing_tiers"]) == 3
    assert analysis["pricing_tiers"][0]["price"] == 39
    assert analysis["customer_pain_points"]


def test_product_analyzer_requires_name():
    with pytest.raises(ValueError):
        analyze_product("  ")


def test_campaign_generator_bilingual_and_forbidden_words():
    brand = BrandProfile(
        brand_name="Test Brand", forbidden_words=["cheap"], target_audience="women 25-40"
    )
    campaign = generate_campaign(
        analyze_product("Glow Serum", description="cheap serum for skin", price=29), brand
    )
    assert campaign["seo"]["description_en"]
    assert campaign["seo"]["description_ar"]
    assert any("\u0600" <= ch <= "\u06ff" for ch in campaign["seo"]["description_ar"])
    platforms = {ad["platform"] for ad in campaign["ads"]}
    assert platforms == {"meta", "tiktok"}
    assert campaign["video_scripts"]
    assert "cheap" not in json.dumps(campaign, ensure_ascii=False).lower()


def test_export_bundle_writes_markdown_and_json(tmp_path):
    analysis = analyze_product("Glow Serum", description="serum for skin", price=29)
    campaign = generate_campaign(analysis, BrandProfile(brand_name="Test Brand"))
    result = export_bundle({"analysis": analysis, "campaign": campaign}, tmp_path)
    md = tmp_path / "glow-serum.md"
    js = tmp_path / "glow-serum.json"
    assert result["slug"] == "glow-serum"
    assert md.exists() and "Glow Serum" in md.read_text(encoding="utf-8")
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["campaign"]["seo"]["description_ar"]
