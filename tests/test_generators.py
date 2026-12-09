"""Unit tests for M3: hardened SVG v2, Unicode UTM builder, formula-safe exporters, and preview."""
from __future__ import annotations

import hashlib
import io
import json
import xml.etree.ElementTree as ET
import zipfile

import pytest

from agents.orchestrator import run_campaign
from generators.exporter import (
    campaign_svgs,
    export_bundle_zip,
    export_zip_bytes,
    google_ads_csv,
    meta_ads_csv,
    preview_html,
    sanitize_campaign_id,
    snapchat_ads_csv,
    tiktok_ads_csv,
    x_ads_csv,
)
from generators.svg_renderer import TEMPLATES, render_svg, render_svg_creatives
from generators.utm_builder import build_utm_url, slugify
from models.schemas import BrandKit, ProductBrief
from tools.brand_memory import BrandProfile
from tools.campaign_generator import generate_campaign
from tools.export_bundle import export_bundle
from tools.product_analyzer import analyze_product


def test_svg_rejects_invalid_hex_and_escapes_xss():
    with pytest.raises(ValueError):
        render_svg("Hello", primary_color='"><script>alert(1)</script>')
    with pytest.raises(ValueError):
        render_svg("Hello", secondary_color="javascript:alert(1)")

    svg = render_svg(
        headline='Offer "50%" <script>alert(1)</script>',
        brand_name="O'Reilly & <Co>",
        cta='Buy "Now"',
        offer="<img src=x onerror=alert(1)>",
        subtext='Sub "text" <svg/onload=1>',
        primary_color="#fff",  # 3-digit hex normalized to #FFFFFF
        secondary_color="#000",
        accent_color="#2563EB",
    )
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "<script>" not in svg
    assert "<img" not in svg
    assert not any(
        elem.tag.lower().endswith("script")
        or any(k.lower().startswith("on") for k in elem.attrib)
        for elem in root.iter()
    )
    # Light primary background (#FFFFFF) must choose dark foreground (#111827) for WCAG contrast
    assert 'fill="#111827"' in svg


def test_svg_four_templates_arabic_rtl_and_safe_zone():
    for tpl in TEMPLATES:
        svg = render_svg(
            "سيروم فيتامين سي للبشرة",
            brand_name="متجر نور",
            size="story",
            template=tpl,
            show_safe_zone=True,
        )
        ET.fromstring(svg)
        assert f'data-template="{tpl}"' in svg
        assert 'dir="rtl"' in svg
        assert 'unicode-bidi="plaintext"' in svg
        assert "اطلب الآن" in svg  # auto-localized Arabic CTA
        assert 'id="safe-zone-guides"' in svg

    all_three = render_svg_creatives("عرض اليوم", template="offer_spotlight")
    assert set(all_three.keys()) == {"square", "story", "landscape"}
    for s in all_three.values():
        ET.fromstring(s)


def test_utm_builder_security_arabic_slugs_and_duplicate_params():
    for bad in ("javascript:alert(1)", "data:text/html,hi", "file:///etc/passwd", "//evil.com/x"):
        with pytest.raises(ValueError):
            build_utm_url(bad, "meta")

    slug_a = slugify("سيروم فيتامين سي")
    slug_b = slugify("كريم ترطيب ليلي")
    assert slug_a != slug_b
    assert slug_a != "campaign" and slug_b != "campaign"
    assert slug_a.isascii() and slug_b.isascii()

    url = build_utm_url(
        "https://store.example.com/p?tag=a&tag=b",
        "google",
        medium="cpc",
        campaign="سيروم فيتامين سي",
        content="rsa-1",
        term="vitamin c serum",
    )
    assert "tag=a" in url and "tag=b" in url
    assert "utm_medium=cpc" in url
    assert "utm_term=vitamin+c+serum" in url or "utm_term=vitamin%20c%20serum" in url


def test_exporter_formula_injection_bom_manifest_and_preview_xss(tmp_path):
    brand = BrandKit(
        brand_name='=CMD|" /C calc"!A0',
        tone="SECRET_INTERNAL_TONE_DO_NOT_LEAK",
        languages="bilingual",
    )
    product = ProductBrief(
        product_name="+SUM(1,2) <script>alert(1)</script>",
        offer="@IMPORTXML('http://evil')",
        monthly_budget=2400,
    )
    plan = run_campaign(
        brand,
        product,
        platforms=["meta_feed", "meta_reels", "tiktok", "snapchat", "google_search", "x"],
    )

    # SVGs must NOT leak brand.tone
    svgs = campaign_svgs(plan)
    for svg in svgs.values():
        assert "SECRET_INTERNAL_TONE_DO_NOT_LEAK" not in svg
        ET.fromstring(svg)

    # CSVs must start with UTF-8 BOM and neutralize formulas
    for csv_fn in (meta_ads_csv, google_ads_csv, tiktok_ads_csv, snapchat_ads_csv, x_ads_csv):
        content = csv_fn(plan)
        assert content.startswith("\ufeff")
        assert "'+SUM(1,2)" in content

    # HTML preview must escape script tags and sandbox SVGs in data-URI <img>
    html_out = preview_html(plan)
    assert "<script>alert(1)</script>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out
    assert "data:image/svg+xml;base64," in html_out

    # ZIP manifest SHA-256 integrity
    zbytes = export_zip_bytes(plan, template="minimal_card")
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        names = set(zf.namelist())
        for expected in (
            "playbook.md",
            "campaign.json",
            "meta_ads.csv",
            "google_ads.csv",
            "tiktok_ads.csv",
            "snapchat_ads.csv",
            "x_ads.csv",
            "prompt_pack.md",
            "preview.html",
            "manifest.json",
            "creatives/square.svg",
            "creatives/story.svg",
            "creatives/landscape.svg",
        ):
            assert expected in names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        for fname, info in manifest["files"].items():
            raw = zf.read(fname)
            assert info["size_bytes"] == len(raw)
            assert info["sha256"] == hashlib.sha256(raw).hexdigest()

    # Path traversal guard on sanitize_campaign_id and export_bundle_zip
    with pytest.raises(ValueError):
        sanitize_campaign_id("../../etc/passwd")
    bad_plan = dict(plan, campaign_id="../../etc/passwd")
    with pytest.raises(ValueError):
        export_bundle_zip(bad_plan, tmp_path)

    out_zip = export_bundle_zip(plan, tmp_path)
    assert out_zip.parent == tmp_path.resolve()
    assert out_zip.exists()


def test_legacy_export_bundle_arabic_unique_slugs_and_currency(tmp_path):
    brand = BrandProfile(brand_name="متجر نور")
    a1 = analyze_product("سيروم فيتامين سي", description="سيروم للبشرة", price=120, currency="SAR")
    a2 = analyze_product("كريم ترطيب ليلي", description="كريم للبشرة", price=95, currency="SAR")
    r1 = export_bundle({"analysis": a1, "campaign": generate_campaign(a1, brand)}, tmp_path)
    r2 = export_bundle({"analysis": a2, "campaign": generate_campaign(a2, brand)}, tmp_path)
    assert r1["slug"] != r2["slug"]
    md = (tmp_path / f"{r1['slug']}.md").read_text(encoding="utf-8")
    assert "SAR" in md
    assert "Tone:" not in md
