"""Tier 2 E2E Tests: 56 Category-Partition, Boundary Value Analysis, Arabic & Security tests."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlparse

import pytest
from pydantic import ValidationError

from tests_e2e.helpers import (
    ALL_SVG_SIZES,
    EXAMPLES_DIR,
    SRC_DIR,
    assert_csv_formula_safe,
    build_six_platform_plan_dict,
    check_svg_landscape_no_overlap,
    has_arabic,
    parse_svg_xml,
    require_attr,
)

pytestmark = pytest.mark.tier2

SAMPLE_METRICS_PATH = EXAMPLES_DIR / "sample_metrics.csv"


# =============================================================================
# Category 1: Config & Schema Boundaries (F01, F02, F12) — 10 Tests
# =============================================================================


def test_t2_settings_port_invalid_values_raise_value_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """#1: Out-of-range or non-integer PORT values raise ValueError."""
    settings_cls = require_attr("config", "Settings")
    for bad_port in ("0", "65536", "-1", "99999", "abc", "80.5"):
        monkeypatch.setenv("PORT", bad_port)
        with pytest.raises(ValueError):
            settings_cls.from_env()


def test_t2_settings_port_valid_boundaries_and_empty_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """#2: Empty/whitespace PORT falls back to 8000; boundaries 1 and 65535 succeed."""
    settings_cls = require_attr("config", "Settings")
    for empty_val in ("", "   "):
        monkeypatch.setenv("PORT", empty_val)
        assert settings_cls.from_env().port == 8000

    monkeypatch.setenv("PORT", "1")
    assert settings_cls.from_env().port == 1

    monkeypatch.setenv("PORT", "65535")
    assert settings_cls.from_env().port == 65535


def test_t2_settings_adforge_db_path_alias_and_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#3: ADFORGE_DB_PATH alias, BRAND_MEMORY_DB precedence, and default fallback."""
    settings_cls = require_attr("config", "Settings")
    alias = str(tmp_path / "alias.db")
    primary = str(tmp_path / "primary.db")

    monkeypatch.delenv("BRAND_MEMORY_DB", raising=False)
    monkeypatch.setenv("ADFORGE_DB_PATH", alias)
    assert settings_cls.from_env().brand_memory_db == alias

    monkeypatch.setenv("BRAND_MEMORY_DB", primary)
    monkeypatch.setenv("ADFORGE_DB_PATH", alias)
    assert settings_cls.from_env().brand_memory_db == primary

    monkeypatch.delenv("BRAND_MEMORY_DB", raising=False)
    monkeypatch.delenv("ADFORGE_DB_PATH", raising=False)
    assert settings_cls.from_env().brand_memory_db == "data/brand_memory.db"


def test_t2_brand_kit_invalid_hex_colors_rejected() -> None:
    """#4: Invalid hex colors on primary, secondary, or accent fields raise ValidationError."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    bad_hexes = ("red", "#GGGGGG", "#12345", "#1234567", "111827", "", "#12")
    for field in ("primary_color", "secondary_color", "accent_color"):
        for bad in bad_hexes:
            with pytest.raises((ValidationError, ValueError)):
                brand_kit_cls(**{field: bad})


def test_t2_brand_kit_short_rgb_hex_normalized_to_rrggbb() -> None:
    """#5: Shorthand #RGB hex colors normalize cleanly to #RRGGBB."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    kit = brand_kit_cls(primary_color="#f0a", secondary_color="#0f8", accent_color="#abc")
    assert kit.primary_color.upper() == "#FF00AA"
    assert kit.secondary_color.upper() == "#00FF88"
    assert kit.accent_color.upper() == "#AABBCC"


def test_t2_product_brief_negative_price_and_budget_boundaries() -> None:
    """#6: Negative price/monthly_budget rejected; exact 0.0 lower boundary accepted."""
    brief_cls = require_attr("models.schemas", "ProductBrief")
    for bad_price in (-0.01, -100.0):
        with pytest.raises((ValidationError, ValueError)):
            brief_cls(product_name="Lamp", price=bad_price)

    for bad_budget in (-0.01, -500.0):
        with pytest.raises((ValidationError, ValueError)):
            brief_cls(product_name="Lamp", monthly_budget=bad_budget)

    zero_brief = brief_cls(product_name="Free Sample", price=0.0, monthly_budget=0.0)
    assert zero_brief.price == 0.0
    assert zero_brief.monthly_budget == 0.0


def test_t2_product_brief_discount_percent_exact_range_0_to_95() -> None:
    """#7: discount_percent accepts 0, 95, None and rejects <0 or >95."""
    brief_cls = require_attr("models.schemas", "ProductBrief")
    for valid in (0, 95, None):
        b = brief_cls(product_name="Lamp", discount_percent=valid)
        assert b.discount_percent == valid

    for invalid in (-0.01, -1, 95.01, 96, 100):
        with pytest.raises((ValidationError, ValueError)):
            brief_cls(product_name="Lamp", discount_percent=invalid)


def test_t2_forbidden_url_schemes_rejected_in_brief_and_utm() -> None:
    """#8: javascript:/data:/file:/vbscript: rejected in ProductBrief and build_utm_url; http/https succeed."""
    brief_cls = require_attr("models.schemas", "ProductBrief")
    build_utm_url = require_attr("generators.utm_builder", "build_utm_url")

    forbidden = (
        "javascript:alert(1)",
        "javascript://%0aalert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "vbscript:msgbox(1)",
    )
    for bad_url in forbidden:
        with pytest.raises((ValidationError, ValueError)):
            brief_cls(product_name="Lamp", landing_page_url=bad_url)
        with pytest.raises(ValueError):
            build_utm_url(bad_url, "meta")

    for good_url in ("http://shop.example/p", "https://shop.example/p"):
        brief = brief_cls(product_name="Lamp", landing_page_url=good_url)
        assert brief.landing_page_url == good_url
        out = build_utm_url(good_url, "meta")
        assert out.startswith(good_url)


def test_t2_empty_and_whitespace_product_name_rejected(client: Any) -> None:
    """#9: Empty and whitespace-only product_name rejected in ProductBrief, AdForgeAgent.run, and POST /api/run."""
    brief_cls = require_attr("models.schemas", "ProductBrief")
    agent_cls = require_attr("agent.engine", "AdForgeAgent")
    agent = agent_cls()

    for bad_name in ("", "   "):
        with pytest.raises((ValidationError, ValueError)):
            brief_cls(product_name=bad_name)
        with pytest.raises(ValueError):
            agent.run(product_name=bad_name, description="Valid description")
        resp = client.post("/api/run", json={"product_name": bad_name, "description": "Valid description"})
        assert resp.status_code == 422


def test_t2_platform_x_and_non_negative_performance_metrics() -> None:
    """#10: AdVariant accepts 'x' and rejects 'myspace'; PerformanceMetrics rejects any negative field."""
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    metrics_cls = require_attr("models.schemas", "PerformanceMetrics")

    v = ad_variant_cls(variant_id="x1", platform="x")
    assert v.platform == "x"
    with pytest.raises((ValidationError, ValueError)):
        ad_variant_cls(variant_id="bad1", platform="myspace")

    for field in ("impressions", "clicks", "spend", "conversions", "revenue"):
        kwargs: dict[str, Any] = {
            "variant_id": "m1",
            "platform": "meta_feed",
            "impressions": 1000,
            "clicks": 30,
            "spend": 25.0,
            "conversions": 3,
            "revenue": 120.0,
        }
        kwargs[field] = -1
        with pytest.raises((ValidationError, ValueError)):
            metrics_cls(**kwargs)


# =============================================================================
# Category 2: Arabic RTL, Diacritics, Hamza, Tatweel & Unicode Slugs — 9 Tests
# =============================================================================


def test_t2_arabic_tashkeel_obfuscated_banned_phrase_detected(arabic_brand_kit: Any) -> None:
    """#11: Diacritized (tashkeel) Arabic banned phrases are normalized and blocked by Critic."""
    normalize_arabic = require_attr("agents.compliance", "normalize_arabic")
    contains_phrase = require_attr("agents.compliance", "contains_phrase")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    assert "\u064e" not in normalize_arabic("نَتَائِجُ مَضْمُونَةٌ")
    assert contains_phrase("عِـلَاج مـُعْجِزَة", "معجزة") is True

    for phrase in ("عِـلَاج مـُعْجِزَة", "نَتَائِجُ مَضْمُونَةٌ", "مُعْجِزَةٌ حَقِيقِيَّةٌ"):
        v = ad_variant_cls(
            variant_id="ar-tashkeel",
            platform="meta_feed",
            language="ar",
            hook="إشراقة يومية",
            primary_text=f"منتج مميز يقدم {phrase} للبشرة.",
            headline="عناية متكاملة",
            description="توصيل سريع.",
            cta="اطلب الآن",
            utm_url="https://example.com/ar/item",
        )
        rep = audit_variants([v], brand=arabic_brand_kit)
        assert rep.passed is False
        assert rep.blockers_count >= 1
        assert len(rep.policy_flags) >= 1


def test_t2_arabic_tatweel_obfuscated_banned_phrase_detected(arabic_brand_kit: Any) -> None:
    """#12: Tatweel-elongated Arabic banned phrases are stripped and blocked by Critic."""
    normalize_arabic = require_attr("agents.compliance", "normalize_arabic")
    contains_phrase = require_attr("agents.compliance", "contains_phrase")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    assert "\u0640" not in normalize_arabic("مـــعـــجـــزة")
    assert contains_phrase("مـــعـــجـــزة", "معجزة") is True
    assert contains_phrase("نـتـائـج مـضـمـونـة", "نتائج مضمونة") is True

    for text in ("مـــعـــجـــزة", "نـتـائـج مـضـمـونـة", "يـــشـــفـــي البشرة"):
        v = ad_variant_cls(
            variant_id="ar-tatweel",
            platform="meta_feed",
            language="ar",
            hook="منتج عناية",
            primary_text=f"سيروم يومي {text} خلال أيام.",
            headline="سيروم العناية",
            description="توصيل سريع.",
            cta="اطلب الآن",
            utm_url="https://example.com/ar/item",
        )
        rep = audit_variants([v], brand=arabic_brand_kit)
        assert rep.passed is False
        assert rep.blockers_count >= 1


def test_t2_arabic_hamza_alef_and_ta_marbuta_equivalence(brand_kit_factory: Callable[..., Any]) -> None:
    """#13: Hamza/alef (أ/إ/آ/ا) and ta-marbuta/ha (ة/ه) variants match forbidden claims."""
    normalize_arabic = require_attr("agents.compliance", "normalize_arabic")
    contains_phrase = require_attr("agents.compliance", "contains_phrase")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    brand = brand_kit_factory(languages="ar", forbidden_claims=["أفضل علاج", "إنتاج مضمون", "معجزة"])
    assert normalize_arabic("أفضل") == normalize_arabic("افضل") == normalize_arabic("آفضل")
    assert normalize_arabic("معجزة") == normalize_arabic("معجزه")

    pairs = [
        ("افضل علاج", "أفضل علاج"),
        ("انتاج مضمون", "إنتاج مضمون"),
        ("آفضل علاج", "أفضل علاج"),
        ("معجزه", "معجزة"),
    ]
    for variant_text, forbidden_claim in pairs:
        assert contains_phrase(variant_text, forbidden_claim) is True
        v = ad_variant_cls(
            variant_id="ar-hamza",
            platform="meta_feed",
            language="ar",
            hook="عناية فائقة",
            primary_text=f"اكتشف {variant_text} الآن.",
            headline="عناية متكاملة",
            description="توصيل سريع.",
            cta="اطلب الآن",
            utm_url="https://example.com/ar/item",
        )
        rep = audit_variants([v], brand=brand)
        assert rep.passed is False
        assert rep.blockers_count >= 1


def test_t2_pure_arabic_unicode_slugs_distinct_and_deterministic() -> None:
    """#14: Pure Arabic product names produce distinct, deterministic, non-'campaign' ASCII slugs."""
    slugify = require_attr("generators.utm_builder", "slugify")
    build_utm_url = require_attr("generators.utm_builder", "build_utm_url")

    p1 = "قهوة عربية فاخرة"
    p2 = "سيروم فيتامين سي"
    s1 = slugify(p1)
    s2 = slugify(p2)

    assert s1 and re.fullmatch(r"[a-z0-9-]+", s1)
    assert s2 and re.fullmatch(r"[a-z0-9-]+", s2)
    assert s1 != "campaign" and s2 != "campaign"
    assert s1 != s2
    assert slugify(p1) == s1

    u1 = build_utm_url("https://store.example/p", source="meta_feed", campaign=p1)
    u2 = build_utm_url("https://store.example/p", source="meta_feed", campaign=p2)
    c1 = dict(parse_qsl(urlparse(u1).query))["utm_campaign"]
    c2 = dict(parse_qsl(urlparse(u2).query))["utm_campaign"]
    assert c1 != c2 and c1 != "campaign" and c2 != "campaign"


def test_t2_utm_builder_duplicate_query_params_and_utm_term() -> None:
    """#15: build_utm_url preserves duplicate query parameters and emits utm_term + utm_medium=cpc."""
    build_utm_url = require_attr("generators.utm_builder", "build_utm_url")
    url = build_utm_url(
        "https://store.example/item?tag=ar&tag=vip",
        source="google_search",
        medium="cpc",
        campaign="عطر عود فاخر",
        content="v1",
        term="عطر عود",
    )
    qsl = parse_qsl(urlparse(url).query)
    qmap = dict(qsl)
    assert ("tag", "ar") in qsl
    assert ("tag", "vip") in qsl
    assert qmap["utm_medium"] == "cpc"
    assert qmap.get("utm_term")
    assert qmap["utm_campaign"] != "campaign"


def test_t2_legacy_export_bundle_arabic_products_no_filename_collision(tmp_path: Path) -> None:
    """#16: Two pure-Arabic legacy export_bundle calls into the same directory never overwrite each other."""
    export_bundle = require_attr("tools.export_bundle", "export_bundle")
    out_dir = tmp_path / "legacy_arabic"

    r1 = export_bundle(
        product_name="قهوة عربية فاخرة",
        analysis={"product_name": "قهوة عربية فاخرة", "category": "food", "price": 85},
        campaign={"seo": {"title_ar": "قهوة عربية"}, "ads": {}, "video_scripts": {}},
        critique={"passed": True, "score": 95},
        output_dir=out_dir,
    )
    r2 = export_bundle(
        product_name="سيروم فيتامين سي",
        analysis={"product_name": "سيروم فيتامين سي", "category": "skincare", "price": 120},
        campaign={"seo": {"title_ar": "سيروم فيتامين سي"}, "ads": {}, "video_scripts": {}},
        critique={"passed": True, "score": 95},
        output_dir=out_dir,
    )

    assert r1["slug"] != "campaign" and r2["slug"] != "campaign"
    assert r1["slug"] != r2["slug"]
    assert Path(r1["markdown_path"]).exists() and Path(r2["markdown_path"]).exists()
    assert Path(r1["json_path"]).exists() and Path(r2["json_path"]).exists()
    assert Path(r1["markdown_path"]) != Path(r2["markdown_path"])


def test_t2_svg_rtl_detection_extended_arabic_unicode_blocks_and_bidi() -> None:
    """#17: Extended Arabic Unicode blocks trigger dir='rtl' and unicode-bidi='plaintext'; EN uses dir='ltr'."""
    render_svg = require_attr("generators.svg_renderer", "render_svg")

    rtl_samples = (
        "قهوة مختصة",
        "\uFE8D\uFEDF\uFECC\uFEAE\uFE91\uFEF2",
        "\u0750\u0751",
        "\u08A0\u08A1",
        "خصم 30% Black Friday",
    )
    for sample in rtl_samples:
        svg = render_svg(headline=sample, brand_name="متجر", cta="اطلب الآن")
        root = parse_svg_xml(svg)
        assert root.attrib.get("dir") == "rtl", f"Expected dir='rtl' for {sample!r}"
        assert 'unicode-bidi="plaintext"' in svg, f"Expected unicode-bidi='plaintext' for {sample!r}"

    en_svg = render_svg(headline="Specialty Coffee Roasters", brand_name="Roast Lab", cta="Shop Now")
    en_root = parse_svg_xml(en_svg)
    assert en_root.attrib.get("dir") == "ltr"


def test_t2_svg_landscape_1200x628_no_vertical_overlap_long_arabic() -> None:
    """#18: Landscape 1200x628 SVGs with long 4-line Arabic & English headlines keep text within bounds without overlap."""
    render_svg = require_attr("generators.svg_renderer", "render_svg")

    ar_svg = render_svg(
        headline="اكتشف قهوة عربية محمصة طازجاً مع توصيل سريع لجميع مدن الخليج اليوم",
        subtext="نكهة أصيلة وجودة فاخرة مختارة بعناية",
        offer="خصم 30%",
        brand_name="متجر القهوة",
        cta="اطلب الآن",
        size="landscape",
    )
    check_svg_landscape_no_overlap(ar_svg, canvas_height=628.0)

    en_svg = render_svg(
        headline="Discover Freshly Roasted Specialty Arabic Coffee Delivered Across The Gulf Today",
        subtext="Authentic craft roast selected carefully for smooth morning brews",
        offer="30% OFF",
        brand_name="Coffee House",
        cta="Order Now",
        size="landscape",
    )
    check_svg_landscape_no_overlap(en_svg, canvas_height=628.0)


def test_t2_campaign_svgs_arabic_localized_cta_and_no_tone_leak() -> None:
    """#19: Arabic campaign_svgs render dir='rtl', localized Arabic CTA (no 'Shop Now'), and never leak brand.tone."""
    campaign_svgs = require_attr("generators.exporter", "campaign_svgs")
    plan = build_six_platform_plan_dict(
        brand_name="متجر القهوة",
        product_name="قهوة عربية مختصة",
        offer="خصم 20%",
        headline="قهوة عربية مختصة محمصة",
        primary_text="نكهة أصيلة وتوصيل سريع.",
        description="محمصة طازجة أسبوعياً.",
        hook="ابدأ يومك بنكهة أصيلة",
        cta="تسوق الآن",
        language="ar",
        tone="UNIQUE_INTERNAL_TONE_SENTINEL",
    )
    svgs = campaign_svgs(plan)
    for size in ALL_SVG_SIZES:
        root = parse_svg_xml(svgs[size])
        assert root.attrib.get("dir") == "rtl"
        assert "Shop Now" not in svgs[size]
        assert "UNIQUE_INTERNAL_TONE_SENTINEL" not in svgs[size]
        assert has_arabic(svgs[size])


# =============================================================================
# Category 3: Compliance & Critic Hard Gate (F05) — 9 Tests
# =============================================================================


def test_t2_critic_hard_gate_prohibited_claim_never_passes(brand_kit_factory: Callable[..., Any]) -> None:
    """#20: A single prohibited claim triggers blocker hard gate even when threshold=0."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    v = ad_variant_cls(
        variant_id="gate-1",
        platform="meta_feed",
        language="en",
        hook="Fresh daily glow",
        primary_text="Hydrating serum for smooth skin.",
        headline="Miracle Serum",
        description="30-day return policy.",
        cta="Shop Now",
        utm_url="https://example.com/serum",
    )
    for thresh in (85, 0):
        rep = audit_variants([v], brand=brand_kit_factory(), threshold=thresh)
        assert rep.passed is False
        assert rep.blockers_count >= 1
        assert len(rep.policy_flags) >= 1
        assert any(i.severity == "blocker" for i in rep.issues)


def test_t2_critic_brand_forbidden_claims_case_and_arabic_insensitive(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """#21: Brand forbidden claims match case-insensitively in EN and diacritic-insensitively in AR."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    brand = brand_kit_factory(forbidden_claims=["cheap", "رخيص"])
    v_en = ad_variant_cls(
        variant_id="case-en",
        platform="meta_feed",
        language="en",
        hook="Save today",
        primary_text="Find CHEAP deals across our store.",
        headline="Everyday Lighting",
        description="Fast delivery.",
        cta="Shop Now",
        utm_url="https://example.com/item",
    )
    v_ar = ad_variant_cls(
        variant_id="case-ar",
        platform="meta_feed",
        language="ar",
        hook="وفر اليوم",
        primary_text="احصل على سعر رَخِيص جداً في متجرنا.",
        headline="إضاءة منزلية",
        description="توصيل سريع.",
        cta="اطلب الآن",
        utm_url="https://example.com/ar/item",
    )
    for variant in (v_en, v_ar):
        rep = audit_variants([variant], brand=brand)
        assert rep.passed is False
        assert rep.blockers_count >= 1


def test_t2_revise_variants_never_restores_pure_english_banned_claim(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """#22: Pure English banned claim fields are replaced with clean non-empty copy and pass re-audit."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    revise_variants = require_attr("agents.critic", "revise_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    brand = brand_kit_factory(languages="en")
    bad = [
        ad_variant_cls(
            variant_id="b1",
            platform="meta_feed",
            language="en",
            headline="miracle",
            hook="miracle",
            primary_text="miracle",
            description="miracle",
            cta="Shop Now",
            utm_url="https://example.com/item",
        )
    ]
    revised = revise_variants(bad, brand=brand)
    v = revised[0]
    for field_val in (v.headline, v.hook, v.primary_text, v.description):
        assert field_val.strip() != ""
        assert "miracle" not in field_val.lower()
    re_audit = audit_variants(revised, brand=brand)
    assert re_audit.blockers_count == 0
    assert re_audit.passed is True


def test_t2_revise_variants_never_restores_pure_arabic_banned_claim(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """#23: Pure Arabic banned claim fields are replaced cleanly without restoring prohibited words."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    revise_variants = require_attr("agents.critic", "revise_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    brand = brand_kit_factory(languages="ar", forbidden_claims=["علاج مضمون"])
    bad = [
        ad_variant_cls(
            variant_id="b_ar",
            platform="meta_feed",
            language="ar",
            headline="علاج مضمون",
            hook="معجزة",
            primary_text="نتائج مضمونة",
            description="يشفي",
            cta="اطلب الآن",
            utm_url="https://example.com/ar/item",
        )
    ]
    revised = revise_variants(bad, brand=brand)
    v = revised[0]
    joined = " ".join([v.headline, v.hook, v.primary_text, v.description])
    for banned in ("علاج مضمون", "معجزة", "نتائج مضمونة", "يشفي"):
        assert banned not in joined
    for field_val in (v.headline, v.hook, v.primary_text, v.description):
        assert field_val.strip() != ""
    re_audit = audit_variants(revised, brand=brand)
    assert re_audit.blockers_count == 0
    assert re_audit.passed is True


def test_t2_compliance_word_boundary_false_positive_guard(brand_kit_factory: Callable[..., Any]) -> None:
    """#24: Substring 'cure' inside 'secure'/'accuracy'/'curated'/'manicure' never triggers false positives."""
    contains_phrase = require_attr("agents.compliance", "contains_phrase")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    benign = "Secure checkout with high accuracy curated manicure set"
    assert contains_phrase(benign, "cure") is False
    assert contains_phrase("Instant cure for dry skin", "cure") is True
    assert contains_phrase("CURE!", "cure") is True

    brand = brand_kit_factory(languages="en")
    clean_v = ad_variant_cls(
        variant_id="fp-safe",
        platform="meta_feed",
        language="en",
        hook="Curated manicure essentials",
        primary_text=benign,
        headline="Curated Manicure Kit",
        description="Secure checkout and fast shipping.",
        cta="Shop Now",
        utm_url="https://example.com/kit",
    )
    clean_rep = audit_variants([clean_v], brand=brand)
    assert clean_rep.passed is True
    assert clean_rep.policy_flags == []
    assert clean_rep.blockers_count == 0

    bad_v = clean_v.model_copy(update={"variant_id": "tp-bad", "primary_text": "Instant cure for dry skin"})
    bad_rep = audit_variants([bad_v], brand=brand)
    assert bad_rep.passed is False


def test_t2_google_search_exclamation_mark_headline_prohibition(brand_kit_factory: Callable[..., Any]) -> None:
    """#25: Google Search headline '!' triggers compliance issue and is stripped by revise_variants."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    revise_variants = require_attr("agents.critic", "revise_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    brand = brand_kit_factory(languages="en")
    with_excl = ad_variant_cls(
        variant_id="g1",
        platform="google_search",
        language="en",
        hook="Tracked shipping",
        primary_text="Order online with fast tracked shipping.",
        headline="Fast Delivery Today!",
        description="Order online with tracked shipping and 30-day returns.",
        cta="Shop Now",
        utm_url="https://example.com/item?utm_medium=cpc",
    )
    without_excl = with_excl.model_copy(update={"variant_id": "g2", "headline": "Fast Delivery Today"})

    rep_bad = audit_variants([with_excl], brand=brand)
    assert len(rep_bad.issues) >= 1 or len(rep_bad.policy_flags) >= 1 or not rep_bad.passed

    revised = revise_variants([with_excl], brand=brand)
    assert "!" not in revised[0].headline
    assert audit_variants(revised, brand=brand).passed is True

    rep_good = audit_variants([without_excl], brand=brand)
    assert rep_good.passed is True
    assert not any("!" in (i.message + i.suggestion) for i in rep_good.issues)


def test_t2_empty_and_whitespace_cta_blocker_and_localized_revision(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """#26: Empty/whitespace CTA is a blocker; revise_variants populates localized EN and AR CTAs."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    revise_variants = require_attr("agents.critic", "revise_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    v_en = ad_variant_cls(
        variant_id="cta-en",
        platform="meta_feed",
        language="en",
        hook="Brighter desk",
        primary_text="Eye-care LED desk lamp.",
        headline="Smart Desk Lamp",
        description="Fast delivery.",
        cta="",
        utm_url="https://example.com/lamp",
    )
    v_ar = ad_variant_cls(
        variant_id="cta-ar",
        platform="meta_feed",
        language="ar",
        hook="إضاءة مريحة",
        primary_text="مصباح مكتب ذكي مريح للعين.",
        headline="مصباح مكتب ذكي",
        description="توصيل سريع.",
        cta="   ",
        utm_url="https://example.com/ar/lamp",
    )

    brand = brand_kit_factory()
    rep = audit_variants([v_en, v_ar], brand=brand)
    assert rep.passed is False
    assert rep.blockers_count >= 1

    revised = revise_variants([v_en, v_ar], brand=brand)
    by_id = {v.variant_id: v for v in revised}
    assert by_id["cta-en"].cta.strip() != ""
    assert by_id["cta-ar"].cta.strip() != "" and has_arabic(by_id["cta-ar"].cta)
    assert audit_variants(revised, brand=brand).passed is True


def test_t2_platform_char_limit_exact_boundary_vs_limit_plus_one(
    brand_kit_factory: Callable[..., Any],
) -> None:
    """#27: Exact platform char limit has 0 char violations; limit+1 triggers char_limit_violations."""
    limits = require_attr("agents.critic", "LIMITS")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    assert "x" in limits
    brand = brand_kit_factory(languages="en")

    cases = [
        ("google_search", "headline", limits["google_search"]["headline"]),
        ("google_search", "description", limits["google_search"]["description"]),
        ("meta_feed", "headline", limits["meta_feed"]["headline"]),
        ("tiktok", "headline", limits["tiktok"]["headline"]),
        ("x", "primary_text", limits["x"]["primary_text"]),
    ]
    for plat, field, limit in cases:
        base_kwargs: dict[str, Any] = {
            "variant_id": f"{plat}-{field}",
            "platform": plat,
            "language": "en",
            "hook": "Clean desk setup",
            "primary_text": "Compact smart desk lamp.",
            "headline": "Smart Desk Lamp",
            "description": "Fast shipping and returns.",
            "cta": "Shop Now",
            "utm_url": "https://example.com/lamp",
        }
        exact_v = ad_variant_cls(**{**base_kwargs, field: "a" * limit})
        over_v = ad_variant_cls(**{**base_kwargs, field: "a" * (limit + 1)})

        exact_rep = audit_variants([exact_v], brand=brand)
        over_rep = audit_variants([over_v], brand=brand)
        assert exact_rep.char_limit_violations == [], f"Unexpected violation at exact {plat}.{field}={limit}"
        assert len(over_rep.char_limit_violations) >= 1, f"Expected violation at {plat}.{field}={limit + 1}"


def test_t2_revise_variants_smart_truncation_respects_limits(brand_kit_factory: Callable[..., Any]) -> None:
    """#28: revise_variants truncates over-length Google headline/description cleanly without trailing spaces."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    revise_variants = require_attr("agents.critic", "revise_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    v = ad_variant_cls(
        variant_id="trunc-1",
        platform="google_search",
        language="en",
        hook="Fresh roasted coffee",
        primary_text="Small-batch roasted beans.",
        headline="Premium Handcrafted Specialty Coffee Beans Roasted Fresh",
        description=(
            "Enjoy freshly roasted single-origin coffee beans delivered weekly to your door "
            "with free nationwide shipping and flexible subscription pauses."
        ),
        cta="Order Now",
        utm_url="https://example.com/coffee?utm_medium=cpc",
    )

    revised = revise_variants([v], brand=brand_kit_factory(languages="en"))
    r = revised[0]
    assert len(r.headline) <= 30
    assert len(r.description) <= 90
    assert not r.headline.endswith(" ")
    assert not r.description.endswith(" ")
    assert audit_variants(revised, brand=brand_kit_factory(languages="en")).char_limit_violations == []


# =============================================================================
# Category 4: Optimizer LFI, Sample Gating & Malformed CSV Boundaries — 11 Tests
# =============================================================================


def test_t2_optimizer_text_parser_blocks_lfi_server_paths() -> None:
    """#29: parse_metrics_csv_text and optimize_csv_text never read server files from path strings."""
    parse_text = require_attr("agents.optimizer", "parse_metrics_csv_text")
    optimize_csv_text = require_attr("agents.optimizer", "optimize_csv_text")

    for lfi_input in ("/etc/passwd", str(SAMPLE_METRICS_PATH)):
        try:
            rows = parse_text(lfi_input)
            assert rows == [], f"LFI path {lfi_input!r} unexpectedly parsed {len(rows)} rows"
        except ValueError:
            pass

        try:
            res = optimize_csv_text(lfi_input)
            assert res["summary"]["variants"] == 0
            assert "root:" not in str(res)
        except ValueError:
            pass


def test_t2_web_api_optimize_blocks_lfi_file_path_upload(client: Any) -> None:
    """#30: POST /api/optimize never reads server paths uploaded as file content (blocks LFI)."""
    for payload in (b"/etc/passwd", str(SAMPLE_METRICS_PATH).encode("utf-8")):
        resp = client.post("/api/optimize", files={"file": ("probe.csv", payload, "text/csv")})
        assert resp.status_code != 500
        assert "root:" not in resp.text
        if resp.status_code == 200:
            assert resp.json()["summary"]["variants"] == 0
        else:
            assert resp.status_code in (400, 422)


def test_t2_mcp_optimize_campaign_metrics_blocks_lfi_paths(mcp_call: Callable[..., Any]) -> None:
    """#31: MCP optimize_campaign_metrics never reads local server paths (blocks LFI)."""
    for lfi_input in (str(SAMPLE_METRICS_PATH), "/etc/passwd"):
        try:
            res = mcp_call("optimize_campaign_metrics", metrics_csv=lfi_input)
        except ValueError:
            continue
        assert "root:" not in str(res)
        if isinstance(res, dict) and "summary" in res:
            assert res["summary"].get("variants", 0) == 0
        else:
            assert isinstance(res, dict) and ("error" in res or res.get("variants") == 0)


def test_t2_optimizer_single_line_over_255_chars_never_raises_oserror() -> None:
    """#32: Single-line strings >255 chars never raise OSError (ENAMETOOLONG)."""
    parse_text = require_attr("agents.optimizer", "parse_metrics_csv_text")
    parse_any = require_attr("agents.optimizer", "parse_metrics_csv")

    long_inputs = (
        "a" * 350,
        "variant_id,platform,impressions,clicks,spend,conversions,revenue," + ("x" * 300),
    )
    for text in long_inputs:
        for fn in (parse_text, parse_any):
            try:
                rows = fn(text)
                assert rows == []
            except ValueError:
                pass


def test_t2_optimizer_full_sample_metrics_csv_text_all_surfaces(
    client: Any,
    mcp_call: Callable[..., Any],
    shipped_fixtures: dict[str, Any],
) -> None:
    """#33: Full 297-byte sample_metrics.csv text succeeds cleanly across Python, Web, and MCP surfaces."""
    optimize_csv_text = require_attr("agents.optimizer", "optimize_csv_text")
    optimize = require_attr("agents.optimizer", "optimize")
    raw_text = shipped_fixtures["sample_metrics_text"]

    py_text = optimize_csv_text(raw_text)
    py_auto = optimize(raw_text)
    web_resp = client.post(
        "/api/optimize",
        files={"file": ("sample_metrics.csv", raw_text.encode("utf-8"), "text/csv")},
    )
    assert web_resp.status_code == 200, web_resp.text
    web_json = web_resp.json()
    mcp_json = mcp_call("optimize_campaign_metrics", metrics_csv=raw_text)

    for res in (py_text, py_auto, web_json, mcp_json):
        assert res["summary"]["variants"] == 5
        assert len(res["round2_variants"]) >= 1
        first = res["metrics"][0]
        for kpi in ("ctr", "cpc", "cpa", "roas"):
            assert kpi in first


def test_t2_optimizer_utf8_bom_csv_parsed_cleanly(client: Any) -> None:
    """#34: UTF-8 BOM CSV preserves exact variant_id without BOM corruption in Python and Web."""
    parse_text = require_attr("agents.optimizer", "parse_metrics_csv_text")
    bom_csv = "\ufeffvariant_id,platform,impressions,clicks,spend,conversions,revenue\nbom-v1,meta_feed,2000,80,100,10,450\n"

    rows = parse_text(bom_csv)
    assert len(rows) == 1
    assert rows[0].variant_id == "bom-v1"
    assert rows[0].roas == pytest.approx(4.5)

    resp = client.post(
        "/api/optimize",
        files={"file": ("bom.csv", bom_csv.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 200
    assert resp.json()["metrics"][0]["variant_id"] == "bom-v1"


def test_t2_web_api_optimize_non_utf8_binary_returns_4xx_never_500(client: Any) -> None:
    """#35: Binary non-UTF-8 upload to POST /api/optimize returns 400/422 JSON error, never 500."""
    resp = client.post(
        "/api/optimize",
        files={"file": ("binary.csv", b"\xff\xfe\x00\x80\x81\x82", "application/octet-stream")},
    )
    assert resp.status_code in (400, 422), f"Expected 400/422, got {resp.status_code}: {resp.text}"
    assert "detail" in resp.json() or "error" in resp.json()


def test_t2_optimizer_non_numeric_cells_clean_error_python_and_web(client: Any) -> None:
    """#36: Non-numeric cells raise ValueError in Python and return 400/422 (never 500) on Web."""
    parse_text = require_attr("agents.optimizer", "parse_metrics_csv_text")
    bad_csvs = (
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\nv1,meta_feed,abc,10,50,2,100\n",
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\nv1,meta_feed,1000,10,not_a_number,2,100\n",
    )
    for bad in bad_csvs:
        with pytest.raises(ValueError):
            parse_text(bad)
        resp = client.post("/api/optimize", files={"file": ("bad.csv", bad.encode("utf-8"), "text/csv")})
        assert resp.status_code in (400, 422), f"Expected 400/422, got {resp.status_code}: {resp.text}"


def test_t2_optimizer_empty_and_header_only_csv_handled_gracefully(client: Any) -> None:
    """#37: Empty, whitespace, and header-only CSVs never raise ZeroDivisionError/IndexError or HTTP 500."""
    parse_text = require_attr("agents.optimizer", "parse_metrics_csv_text")
    cases = (
        "",
        "   \n",
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\n",
    )
    for raw in cases:
        try:
            rows = parse_text(raw)
            assert rows == []
        except ValueError:
            pass

        resp = client.post("/api/optimize", files={"file": ("empty.csv", raw.encode("utf-8"), "text/csv")})
        assert resp.status_code != 500
        if resp.status_code == 200:
            assert resp.json()["summary"]["variants"] == 0
        else:
            assert resp.status_code in (400, 422)


def test_t2_optimizer_currency_comma_numbers_and_column_aliases() -> None:
    """#38: Aliased columns plus currency symbols and thousands commas parse accurately."""
    parse_text = require_attr("agents.optimizer", "parse_metrics_csv_text")
    csv_text = (
        "Ad Name,Platform,Impressions,Link Clicks,Amount Spent,Purchases,Purchase Conversion Value\n"
        'alias-1,meta_feed,"15,000",450,"$1,250.50",50,"SAR 5,002.00"\n'
    )
    rows = parse_text(csv_text)
    assert len(rows) == 1
    m = rows[0]
    assert m.variant_id == "alias-1"
    assert m.impressions == 15000
    assert m.clicks == 450
    assert m.spend == pytest.approx(1250.50)
    assert m.conversions == pytest.approx(50.0)
    assert m.revenue == pytest.approx(5002.0)
    assert m.roas == pytest.approx(4.0, rel=1e-3)


def test_t2_optimizer_low_sample_gating_and_zero_denominator_boundaries() -> None:
    """#39: Exact sample-gating thresholds (500 imps, 15 clicks) and all-zero denominators behave cleanly."""
    metrics_cls = require_attr("models.schemas", "PerformanceMetrics")

    low_imps = metrics_cls(
        variant_id="low-i", platform="meta_feed", impressions=499, clicks=50, spend=50, conversions=10, revenue=500
    ).compute(target_roas=3.0, min_impressions=500, min_clicks=15)
    assert low_imps.sample_sufficient is False
    assert low_imps.action == "gather_data"
    assert low_imps.classification != "winner"

    low_clicks = metrics_cls(
        variant_id="low-c", platform="meta_feed", impressions=1000, clicks=14, spend=50, conversions=5, revenue=500
    ).compute(target_roas=3.0, min_impressions=500, min_clicks=15)
    assert low_clicks.sample_sufficient is False
    assert low_clicks.action == "gather_data"
    assert low_clicks.classification != "winner"

    exact_pass = metrics_cls(
        variant_id="pass-exact", platform="meta_feed", impressions=500, clicks=15, spend=50, conversions=5, revenue=200
    ).compute(target_roas=3.0, min_impressions=500, min_clicks=15)
    assert exact_pass.sample_sufficient is True
    assert exact_pass.classification == "winner"
    assert exact_pass.action == "scale"

    zeros = metrics_cls(
        variant_id="zeros", platform="meta_feed", impressions=0, clicks=0, spend=0, conversions=0, revenue=0
    ).compute(target_roas=3.0, min_impressions=500, min_clicks=15)
    assert zeros.ctr == 0.0 and zeros.cpc == 0.0 and zeros.cpa == 0.0 and zeros.roas == 0.0
    assert zeros.sample_sufficient is False
    assert zeros.action == "gather_data"


# =============================================================================
# Category 5: XSS, CSV Formula Injection & Path Traversal Security — 9 Tests
# =============================================================================


def test_t2_svg_color_attribute_breakout_xss_blocked() -> None:
    """#40: Color attribute breakout XSS payloads are rejected or fully sanitized with zero on* attributes."""
    render_svg = require_attr("generators.svg_renderer", "render_svg")
    payload = '" onload="alert(1)" x="'

    for param in ("primary_color", "secondary_color", "accent_color"):
        try:
            svg = render_svg(headline="Clean Headline", **{param: payload})
        except ValueError:
            continue
        root = parse_svg_xml(svg)
        assert "onload" not in svg.lower()
        for elem in root.iter():
            for attr in elem.attrib:
                assert not attr.lower().startswith("on"), f"Event attribute {attr!r} leaked into SVG"


def test_t2_svg_text_fields_script_and_html_payloads_escaped() -> None:
    """#41: Script/img XSS payloads in SVG text fields are XML-escaped with zero executable tags."""
    render_svg = require_attr("generators.svg_renderer", "render_svg")
    xss = '<script>alert(1)</script><img src=x onerror="alert(1)">'
    svg = render_svg(headline=xss, brand_name=xss, offer=xss, cta=xss, subtext=xss)
    root = parse_svg_xml(svg)
    assert "<script>" not in svg.lower()
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        assert tag not in ("script", "img")
        for attr in elem.attrib:
            assert not attr.lower().startswith("on")


def test_t2_web_ui_html_static_xss_audit(client: Any) -> None:
    """#42: Web Studio HTML avoids raw SVG innerHTML, unescaped log innerHTML, and broken attribute quoting."""
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    assert not re.search(r"svgGallery[^;\n]*\.innerHTML\s*=.*svgs", html)
    assert not re.search(r"\.innerHTML\s*[+]?=\s*`[^`]*\$\{l\.(detail|tool|status)\}", html)

    # Check if an old div.textContent-only esc() is paired with double-quoted data-copy attribute injection
    has_old_textcontent_esc = bool(
        re.search(r"function\s+esc\([^)]*\)\s*\{[^}]*textContent[^}]*innerHTML[^}]*\}", html)
    )
    if has_old_textcontent_esc:
        assert 'data-copy="${esc(' not in html, "Unsafe double-quoted data-copy attribute with textContent esc()"


def test_t2_csv_formula_injection_neutralized_all_five_platforms() -> None:
    """#43: All 5 platform CSV exporters emit UTF-8 BOM and neutralize Excel formula prefixes."""
    meta_ads_csv = require_attr("generators.exporter", "meta_ads_csv")
    google_ads_csv = require_attr("generators.exporter", "google_ads_csv")
    tiktok_ads_csv = require_attr("generators.exporter", "tiktok_ads_csv")
    snapchat_ads_csv = require_attr("generators.exporter", "snapchat_ads_csv")
    x_ads_csv = require_attr("generators.exporter", "x_ads_csv")

    plan = build_six_platform_plan_dict(
        product_name="=CMD|' /C calc'!A0",
        primary_text="+1+1",
        headline="-2+3",
        description="@SUM(1,1)",
        cta="\t=1+1",
        hook=" =1+1",
        per_platform_overrides={
            "google_search": {
                "headlines": ["=CMD|' /C calc'!A0", "+1+1", "-2+3"],
                "descriptions": ["@SUM(1,1)", " =1+1"],
            }
        },
    )
    markers = ("=CMD|' /C calc'!A0", "+1+1", "-2+3", "@SUM(1,1)", "=1+1")

    for exporter in (meta_ads_csv, google_ads_csv, tiktok_ads_csv, snapchat_ads_csv, x_ads_csv):
        raw = exporter(plan)
        assert_csv_formula_safe(raw, markers, require_bom=True)


def test_t2_sanitize_campaign_id_blocks_traversal_crlf_and_quotes() -> None:
    """#44: sanitize_campaign_id accepts valid IDs and rejects traversal, slashes, CRLF, quotes, empty, >64 chars."""
    sanitize_campaign_id = require_attr("generators.exporter", "sanitize_campaign_id")
    assert sanitize_campaign_id("camp_2026-01") == "camp_2026-01"

    dangerous = (
        "../../etc/evil",
        "../secret",
        "dir/file",
        "dir\\file",
        "id\r\nX-Injected: 1",
        'id"; filename="evil.exe',
        "",
        "   ",
        "a" * 100,
    )
    for bad in dangerous:
        with pytest.raises(ValueError):
            sanitize_campaign_id(bad)


def test_t2_export_bundle_zip_blocks_path_traversal(tmp_path: Path) -> None:
    """#45: export_bundle_zip raises ValueError on traversal campaign_id and writes zero files outside out_dir."""
    export_bundle_zip = require_attr("generators.exporter", "export_bundle_zip")
    out_dir = tmp_path / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)

    for bad_id in ("../../etc/evil", "../escaped"):
        plan = build_six_platform_plan_dict(campaign_id=bad_id)
        with pytest.raises(ValueError):
            export_bundle_zip(plan, out_dir)

    zips_outside = [p for p in tmp_path.rglob("*.zip") if out_dir.resolve() not in p.resolve().parents]
    assert zips_outside == []


def test_t2_cli_export_blocks_path_traversal_campaign_id(
    cli_invoke: Callable[..., Any],
    tmp_path: Path,
) -> None:
    """#46: CLI export rejects path-traversal campaign_id with non-zero exit code and zero escaped files."""
    out_dir = tmp_path / "cli_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    res = cli_invoke(["export", "--campaign", "../../etc/evil", "--format", "zip", "--out", str(out_dir)])
    assert res.exit_code != 0
    escaped = [p for p in tmp_path.rglob("*.zip") if out_dir.resolve() not in p.resolve().parents]
    assert escaped == []


def test_t2_web_download_endpoints_block_traversal_and_crlf_headers(client: Any) -> None:
    """#47: Web download endpoints block traversal, CRLF, and quote-injected campaign IDs cleanly."""
    bad_segments = ("..%2F..%2Fetc%2Fevil", "abc%0d%0aX-Injected:1", 'abc"quote')
    for seg in bad_segments:
        for suffix in ("export.zip", "meta.csv", "google.csv"):
            resp = client.get(f"/api/campaigns/{seg}/{suffix}")
            assert resp.status_code in (400, 404, 422), (
                f"GET /api/campaigns/{seg}/{suffix} returned unexpected {resp.status_code}"
            )
            assert "x-injected" not in {k.lower() for k in resp.headers.keys()}


def test_t2_preview_html_escapes_xss_payloads() -> None:
    """#48: preview_html escapes script tags and event handler attributes across all campaign fields."""
    preview_html = require_attr("generators.exporter", "preview_html")
    xss_script = "<script>alert('xss')</script>"
    xss_attr = '" onmouseover="alert(1)'
    plan = build_six_platform_plan_dict(
        brand_name=f"Brand {xss_script}",
        product_name=f"Prod {xss_attr}",
        offer=f"Offer {xss_script}",
        headline=f"Head {xss_attr}",
        primary_text=f"Body {xss_script}",
        hook=f"Hook {xss_attr}",
        cta=f"CTA {xss_script}",
    )
    html = preview_html(plan)
    assert xss_script not in html
    assert 'onmouseover="alert(1)"' not in html
    assert "&lt;script&gt;" in html


# =============================================================================
# Category 6: Web API Auth, Upload Limit, Validation, Headers & CLI — 8 Tests
# =============================================================================


def test_t2_web_api_key_rejects_missing_and_wrong_credentials(make_client: Callable[..., Any]) -> None:
    """#49: Protected /api/* endpoints reject missing/wrong keys (401/403) while /health stays 200."""
    auth_client = make_client(api_key="top-secret-key")
    assert auth_client.get("/health").status_code == 200

    bad_header_sets = (
        {},
        {"X-API-Key": "wrong"},
        {"Authorization": "Bearer wrong"},
    )
    for headers in bad_header_sets:
        assert auth_client.get("/api/brands", headers=headers).status_code in (401, 403)
        assert auth_client.get("/api/campaigns", headers=headers).status_code in (401, 403)
        assert (
            auth_client.post(
                "/api/campaigns/create",
                json={"brand_name": "B", "product_name": "P"},
                headers=headers,
            ).status_code
            in (401, 403)
        )
        assert (
            auth_client.post(
                "/api/optimize",
                files={"file": ("m.csv", b"variant_id,platform\n", "text/csv")},
                headers=headers,
            ).status_code
            in (401, 403)
        )


def test_t2_web_api_key_accepts_x_api_key_and_bearer_header(make_client: Callable[..., Any]) -> None:
    """#50: Protected /api/* endpoints accept both X-API-Key and Authorization: Bearer."""
    auth_client = make_client(api_key="top-secret-key")
    for headers in (
        {"X-API-Key": "top-secret-key"},
        {"Authorization": "Bearer top-secret-key"},
    ):
        assert auth_client.get("/api/campaigns", headers=headers).status_code == 200
        assert auth_client.get("/api/brands", headers=headers).status_code == 200


def test_t2_web_api_optimize_max_upload_bytes_413_boundary(make_client: Callable[..., Any]) -> None:
    """#51: POST /api/optimize returns 413 when upload exceeds MAX_UPLOAD_BYTES and 200 when within limit."""
    limited_client = make_client(max_upload_bytes=128)

    oversize = (
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\n"
        + ("v1,meta_feed,2000,80,100,10,450\n" * 10)
    ).encode("utf-8")
    assert len(oversize) > 128
    resp_over = limited_client.post("/api/optimize", files={"file": ("big.csv", oversize, "text/csv")})
    assert resp_over.status_code == 413

    compact = b"variant_id,platform,impressions,clicks,spend,conversions,revenue\nv1,meta_feed,2000,80,100,10,450\n"
    assert len(compact) <= 128
    resp_ok = limited_client.post("/api/optimize", files={"file": ("ok.csv", compact, "text/csv")})
    assert resp_ok.status_code == 200, resp_ok.text


def test_t2_web_api_create_campaign_invalid_payloads_return_422_never_500(client: Any) -> None:
    """#52: Invalid campaign payloads return strict HTTP 422 validation errors, never 500."""
    base = {
        "brand_name": "Valid Brand",
        "product_name": "Valid Lamp",
        "description": "Eye-care LED desk lamp",
        "price": 149.0,
        "currency": "SAR",
        "primary_color": "#0F172A",
        "secondary_color": "#F59E0B",
        "accent_color": "#38BDF8",
        "budget": 2000.0,
        "platforms": ["meta_feed"],
        "landing_page_url": "https://example.com/lamp",
    }
    invalid_overrides: list[dict[str, Any]] = [
        {"primary_color": "red"},
        {"secondary_color": "#GGGGGG"},
        {"budget": -100},
        {"price": -5},
        {"platforms": ["myspace"]},
        {"landing_page_url": "javascript:alert(1)"},
        {"product_name": "   "},
    ]
    for override in invalid_overrides:
        resp = client.post("/api/campaigns/create", json={**base, **override})
        assert resp.status_code == 422, f"Override {override} returned {resp.status_code}: {resp.text}"


def test_t2_web_api_nonexistent_campaign_and_brand_return_404(client: Any) -> None:
    """#53: Nonexistent campaign and brand endpoints return HTTP 404."""
    missing_id = "does-not-exist-999"
    assert client.get(f"/api/campaigns/{missing_id}").status_code == 404
    assert client.delete(f"/api/campaigns/{missing_id}").status_code == 404
    assert client.get(f"/api/campaigns/{missing_id}/export.zip").status_code == 404
    assert client.get(f"/api/campaigns/{missing_id}/meta.csv").status_code == 404
    assert client.get(f"/api/campaigns/{missing_id}/google.csv").status_code == 404
    assert client.get("/api/brand/GhostBrand999").status_code == 404
    del_brand = client.delete("/api/brands/GhostBrand999")
    if del_brand.status_code == 405:
        del_brand = client.delete("/api/brand/GhostBrand999")
    assert del_brand.status_code == 404


def test_t2_web_api_security_headers_and_content_disposition_attachment(client: Any) -> None:
    """#54: Responses include nosniff + X-Frame-Options; downloads set Content-Disposition: attachment."""
    created = client.post(
        "/api/campaigns/create",
        json={
            "brand_name": "Header Brand",
            "product_name": "Header Lamp",
            "description": "LED desk lamp",
            "price": 99.0,
            "platforms": ["meta_feed", "google_search"],
            "landing_page_url": "https://example.com/lamp",
        },
    )
    assert created.status_code == 200
    cid = created.json()["campaign_id"]

    for path in ("/", "/health"):
        r = client.get(path)
        assert r.status_code == 200
        assert r.headers.get("x-content-type-options", "").lower() == "nosniff"
        assert r.headers.get("x-frame-options", "").upper() in ("DENY", "SAMEORIGIN")

    for dl in (f"/api/campaigns/{cid}/export.zip", f"/api/campaigns/{cid}/meta.csv", f"/api/campaigns/{cid}/google.csv"):
        r = client.get(dl)
        assert r.status_code == 200
        cd = r.headers.get("content-disposition", "").lower()
        assert "attachment" in cd and "filename=" in cd
        assert r.headers.get("x-content-type-options", "").lower() == "nosniff"


def test_t2_cli_error_exit_codes_missing_files_campaigns_and_bad_format(
    cli_invoke: Callable[..., Any],
    tmp_path: Path,
    shipped_fixtures: dict[str, Any],
) -> None:
    """#55: CLI returns non-zero exit codes for missing files, unknown campaigns, and unsupported export format."""
    out_dir = tmp_path / "cli_err_out"
    out_dir.mkdir(parents=True, exist_ok=True)

    r_brief = cli_invoke(["create", "--brief", str(tmp_path / "nonexistent.json")])
    assert r_brief.exit_code != 0

    r_iter_missing_file = cli_invoke(["iterate", "--campaign", "nope", "--metrics", str(tmp_path / "no.csv")])
    assert r_iter_missing_file.exit_code != 0

    r_iter_missing_camp = cli_invoke(
        ["iterate", "--campaign", "nope", "--metrics", str(shipped_fixtures["sample_metrics_path"])]
    )
    assert r_iter_missing_camp.exit_code != 0

    r_exp_missing = cli_invoke(["export", "--campaign", "nope", "--format", "zip", "--out", str(out_dir)])
    assert r_exp_missing.exit_code != 0

    created = cli_invoke(["create", "--product", "Format Test Lamp", "--json"])
    assert created.exit_code == 0, created.output
    # Extract campaign_id cleanly via regex or json
    cid_match = re.search(r'"campaign_id"\s*:\s*"([^"]+)"', created.stdout)
    assert cid_match, f"Could not find campaign_id in output: {created.stdout}"
    cid = cid_match.group(1)

    r_bad_fmt = cli_invoke(["export", "--campaign", cid, "--format", "bogus_fmt", "--out", str(out_dir)])
    assert r_bad_fmt.exit_code != 0


def test_t2_lazy_import_web_and_mcp_no_import_time_db_creation(tmp_path: Path) -> None:
    """#56: Importing web.app and mcp_server in a clean subprocess creates zero SQLite DB files at import time."""
    uncreated_db = tmp_path / "never_created.db"
    env = {
        **os.environ,
        "PYTHONPATH": str(SRC_DIR),
        "BRAND_MEMORY_DB": str(uncreated_db),
        "ADFORGE_DB_PATH": str(uncreated_db),
        "OUTPUTS_DIR": str(tmp_path / "never_outputs"),
        "LLM_PROVIDER": "mock",
    }
    proc = subprocess.run(
        [sys.executable, "-c", "import web.app; import mcp_server"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Import subprocess failed: {proc.stderr}"
    assert not uncreated_db.exists(), f"Import side effect created DB at {uncreated_db}"
