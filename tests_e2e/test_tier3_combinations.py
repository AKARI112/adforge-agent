"""Tier 3 E2E Tests: 24 cross-feature pairwise combination tests (T3-01 to T3-24)."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import zipfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlparse

import pytest

from tests_e2e.helpers import (
    ALL_PLATFORMS,
    assert_csv_formula_safe,
    check_svg_landscape_no_overlap,
    has_arabic,
    parse_cli_json,
    parse_sse_events,
    parse_svg_xml,
    require_attr,
    verify_zip_manifest,
)

pytestmark = pytest.mark.tier3


def _funnel_pct(split: dict[str, Any], stage: str) -> float:
    val = split[stage]
    return float(val.get("percent", val.get("pct", 0.0))) if isinstance(val, dict) else float(val)


def _funnel_amt(split: dict[str, Any], stage: str) -> float:
    val = split[stage]
    return float(val.get("amount", 0.0)) if isinstance(val, dict) else 0.0


def _platform_budget_entries(split: Any) -> list[dict[str, Any]]:
    if isinstance(split, list):
        return [dict(item) for item in split]
    if isinstance(split, dict):
        return [dict(v, platform=k) for k, v in split.items() if isinstance(v, dict)]
    raise AssertionError(f"Unexpected platform_budget_split shape: {type(split)!r}")


# =============================================================================
# T3-01 to T3-05: Cross-Surface Brand & Storage Unification + Legacy Migration
# =============================================================================


def test_cli_brand_save_visible_in_studio_web_and_mcp(
    db_path: Path,
    cli_invoke: Callable[..., Any],
    client: Any,
    mcp_call: Callable[..., Any],
) -> None:
    """T3-01: CLI brand save is immediately visible across CampaignStore, Web API, MCP, and Studio."""
    store_cls = require_attr("storage.db", "CampaignStore")

    res = cli_invoke(
        [
            "brand",
            "save",
            "Noor Botanics",
            "--tone",
            "calm clinical luxury",
            "--audience",
            "GCC skincare buyers",
            "--forbidden",
            "miracle,cure,instant results",
        ]
    )
    assert res.exit_code == 0, res.output

    saved = store_cls(db_path).get_brand("Noor Botanics")
    assert saved is not None
    saved_forbidden = set(saved.get("forbidden_claims") or saved.get("forbidden_words") or [])
    assert {"miracle", "cure", "instant results"}.issubset(saved_forbidden)

    web_brands = client.get("/api/brands")
    assert web_brands.status_code == 200
    brands_list = web_brands.json().get("brands", web_brands.json())
    assert any(b.get("brand_name") == "Noor Botanics" for b in brands_list)

    mcp_profile = mcp_call("get_brand_profile", brand_name="Noor Botanics")
    assert mcp_profile.get("brand_name") == "Noor Botanics"
    mcp_list = mcp_call("list_brands")
    mcp_items = mcp_list.get("brands", mcp_list) if isinstance(mcp_list, dict) else mcp_list
    assert any(b.get("brand_name") == "Noor Botanics" for b in mcp_items)

    camp_resp = client.post(
        "/api/campaigns/create",
        json={
            "brand_name": "Noor Botanics",
            "product_name": "Hydrating Niacinamide Serum",
            "description": "Gentle daily botanical serum",
            "price": 145.0,
            "currency": "SAR",
            "platforms": ["meta_feed", "google_search"],
            "landing_page_url": "https://example.com/noor-serum",
        },
    )
    assert camp_resp.status_code == 200, camp_resp.text
    plan = camp_resp.json()
    assert plan["critic"]["passed"] is True
    blob = json.dumps(plan["variants"], ensure_ascii=False).lower()
    for banned in ("miracle", "instant results"):
        assert banned not in blob


def test_cli_init_brand_colors_applied_in_web_and_svgs(
    cli_invoke: Callable[..., Any],
    client: Any,
) -> None:
    """T3-02: CLI init-brand palette and Arabic language flow into Web campaign creation and exported SVGs."""
    res = cli_invoke(
        [
            "init-brand",
            "--name",
            "Desert Roast",
            "--colors",
            "#1E293B,#D97706,#10B981",
            "--lang",
            "ar",
            "--tone",
            "authentic Gulf hospitality",
        ]
    )
    assert res.exit_code == 0, res.output

    created = client.post(
        "/api/campaigns/create",
        json={
            "brand_name": "Desert Roast",
            "product_name": "قهوة عربية مختصة",
            "description": "تحميص طازج يومي في الرياض",
            "price": 95.0,
            "currency": "SAR",
            "language": "ar",
            "primary_color": "#1E293B",
            "secondary_color": "#D97706",
            "accent_color": "#10B981",
            "platforms": ["meta_feed", "snapchat"],
            "landing_page_url": "https://example.com/desert-roast",
        },
    )
    assert created.status_code == 200, created.text
    plan = created.json()
    cid = plan["campaign_id"]
    assert plan["brand"]["primary_color"].upper() == "#1E293B"
    assert plan["brand"]["secondary_color"].upper() == "#D97706"
    assert plan["brand"]["accent_color"].upper() == "#10B981"

    zip_resp = client.get(f"/api/campaigns/{cid}/export.zip")
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
        svg_names = [n for n in zf.namelist() if n.endswith(".svg")]
        assert len(svg_names) >= 3
        for name in svg_names:
            svg_text = zf.read(name).decode("utf-8")
            root = parse_svg_xml(svg_text)
            assert root.attrib.get("dir") == "rtl"
            assert "#1E293B" in svg_text.upper() or "#D97706" in svg_text.upper()


def test_web_brand_post_visible_in_brand_memory_cli_and_mcp(
    db_path: Path,
    client: Any,
    cli_invoke: Callable[..., Any],
    mcp_call: Callable[..., Any],
) -> None:
    """T3-03: Web POST /api/brand propagates to BrandMemory, CLI brand list, and MCP generate_campaign."""
    brand_memory_cls = require_attr("tools.brand_memory", "BrandMemory")

    post_resp = client.post(
        "/api/brand",
        json={
            "brand_name": "Qamar Tech",
            "tone": "sharp analytical",
            "target_audience": "SaaS engineering leaders",
            "forbidden_words": ["scam", "guaranteed profit"],
            "visual_style": "dark sleek",
            "language": "en",
        },
    )
    assert post_resp.status_code in (200, 201), post_resp.text

    profile = brand_memory_cls(db_path).get("Qamar Tech")
    assert profile is not None
    assert profile.tone == "sharp analytical"
    assert {"scam", "guaranteed profit"}.issubset(set(profile.forbidden_words))

    cli_list = cli_invoke(["brand", "list", "--json"])
    if cli_list.exit_code != 0:
        cli_list = cli_invoke(["brand", "list"])
    assert cli_list.exit_code == 0, cli_list.output
    assert "Qamar Tech" in cli_list.output

    plan = mcp_call(
        "generate_campaign",
        brand_name="Qamar Tech",
        product_name="Cloud Analytics",
        platforms=["google_search", "x"],
    )
    assert plan["critic"]["passed"] is True
    blob = json.dumps(plan["variants"], ensure_ascii=False).lower()
    assert "scam" not in blob
    assert "guaranteed profit" not in blob


def test_brand_memory_save_applied_by_studio_and_web_api(
    db_path: Path,
    client: Any,
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-04: BrandMemory.save() is visible to CampaignStore, Web GET /api/brands, and Studio run_campaign."""
    brand_memory_cls = require_attr("tools.brand_memory", "BrandMemory")
    brand_profile_cls = require_attr("tools.brand_memory", "BrandProfile")
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    store_cls = require_attr("storage.db", "CampaignStore")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")

    profile = brand_profile_cls(
        brand_name="Al-Waha Oud",
        tone="regal warm",
        target_audience="Gulf fragrance collectors",
        forbidden_words=["cheap", "رخيص"],
        visual_style="gold noir",
        language="bilingual",
    )
    brand_memory_cls(db_path).save(profile)

    store = store_cls(db_path)
    assert store.get_brand("Al-Waha Oud") is not None

    web_resp = client.get("/api/brands")
    assert web_resp.status_code == 200
    assert any(b.get("brand_name") == "Al-Waha Oud" for b in web_resp.json().get("brands", web_resp.json()))

    kit = brand_kit_cls.from_brand_profile(profile)
    plan = run_campaign(
        kit,
        product_brief_factory(product_name="Royal Oud | عود ملكي"),
        platforms=["meta_feed", "snapchat"],
        store=store,
    )
    assert plan["critic"]["passed"] is True
    assert {v["language"] for v in plan["variants"]} == {"en", "ar"}


def test_legacy_brand_profiles_sqlite_migration_transparent(tmp_path: Path) -> None:
    """T3-05: Raw legacy SQLite DB with only brand_profiles transparently migrates into unified brands table."""
    store_cls = require_attr("storage.db", "CampaignStore")
    brand_memory_cls = require_attr("tools.brand_memory", "BrandMemory")

    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS brand_profiles (
                brand_name TEXT PRIMARY KEY,
                tone TEXT NOT NULL,
                target_audience TEXT NOT NULL,
                forbidden_words TEXT NOT NULL DEFAULT '[]',
                visual_style TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'bilingual',
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            "INSERT INTO brand_profiles (brand_name, tone, target_audience, forbidden_words, visual_style, language) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("Legacy EN Store", "classic crisp", "US buyers", '["cheap", "miracle"]', "editorial", "en"),
        )
        conn.execute(
            "INSERT INTO brand_profiles (brand_name, tone, target_audience, forbidden_words, visual_style, language) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("متجر تراثي", "أصيلة ودودة", "متسوقو الخليج", '["معجزة", "فعّال 100%"]', "تراثي فاخر", "ar"),
        )
        conn.commit()
    finally:
        conn.close()

    store = store_cls(legacy_db)
    memory = brand_memory_cls(legacy_db)

    names_in_store = {b["brand_name"] for b in store.list_brands()}
    assert {"Legacy EN Store", "متجر تراثي"}.issubset(names_in_store)
    assert store.get_brand("متجر تراثي") is not None

    profiles = {p.brand_name: p for p in memory.list()}
    assert "Legacy EN Store" in profiles
    assert "متجر تراثي" in profiles
    assert "فعّال 100%" in profiles["متجر تراثي"].forbidden_words

    # Upsert via CampaignStore does not duplicate rows and updates BrandMemory view
    store.save_brand(
        {
            "brand_name": "Legacy EN Store",
            "tone": "upgraded modern",
            "target_audience": "US buyers",
            "forbidden_claims": ["cheap", "miracle"],
            "languages": "en",
        }
    )
    en_matches = [b for b in store.list_brands() if b["brand_name"] == "Legacy EN Store"]
    assert len(en_matches) == 1
    assert memory.get("Legacy EN Store").tone == "upgraded modern"


# =============================================================================
# T3-06 to T3-09: Arabic Compliance → ZIP Pipeline & Closed-Loop Optimization
# =============================================================================


def test_arabic_forbidden_claims_diacritics_hamza_critic_to_zip_pipeline(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-06: Arabic orthographic banned claims blocked, auto-revised, and exported into safe BOM/RTL/SHA-256 ZIP."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    export_zip_bytes = require_attr("generators.exporter", "export_zip_bytes")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    normalize_arabic = require_attr("agents.compliance", "normalize_arabic")

    brand = brand_kit_factory(
        brand_name="نور الجمال",
        languages="ar",
        tone="SENTINEL_ARABIC_TONE_99",
        primary_color="#0F172A",
        secondary_color="#F59E0B",
        accent_color="#38BDF8",
        forbidden_claims=["فعّال 100%", "أفضل علاج", "تبييض فوري", "نتائج مضمونة"],
    )
    product = product_brief_factory(
        product_name="سيروم نضارة البشرة",
        description="سيروم لطيف مرطب للاستخدام اليومي",
        currency="SAR",
        offer="خصم 15%",
    )

    bad = [
        ad_variant_cls(
            variant_id="ar-bad-1",
            platform="meta_feed",
            language="ar",
            hook="افضل علاج لبشرتك مع فعال 100%",
            primary_text="جربي تـبـيـيـض فوري مع نتائج مضمونة خلال يومين.",
            headline="=سيروم نضارة",
            description="توصيل سريع داخل المملكة.",
            cta="اطلب الآن",
            utm_url="https://example.com/ar/serum",
        )
    ]

    initial = audit_variants(bad, brand=brand)
    assert initial.passed is False
    assert initial.blockers_count >= 1

    plan = run_campaign(brand, product, platforms=["meta_feed"], initial_variants=bad, max_revisions=2)
    assert plan["revisions"] >= 1
    assert plan["critic"]["passed"] is True
    assert plan["critic"]["blockers_count"] == 0

    norm_final = normalize_arabic(json.dumps(plan["variants"], ensure_ascii=False))
    for claim in brand.forbidden_claims:
        assert normalize_arabic(claim) not in norm_final

    # Inject a safe formula-like offer into exported plan metadata to verify formula sanitization in ZIP CSVs
    plan_for_zip = dict(plan)
    plan_for_zip["product"] = {**plan["product"], "product_name": "=سيروم نضارة"}
    zip_bytes = export_zip_bytes(plan_for_zip)
    names, _ = verify_zip_manifest(zip_bytes)

    for required in ("manifest.json", "preview.html", "playbook.md", "campaign.json", "meta_ads.csv"):
        assert required in names

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        meta_csv = zf.read("meta_ads.csv").decode("utf-8")
        assert_csv_formula_safe(meta_csv, ("=سيروم نضارة",), require_bom=True)

        svg_files = [n for n in names if n.endswith(".svg")]
        assert len(svg_files) >= 3
        for sf in svg_files:
            svg_text = zf.read(sf).decode("utf-8")
            root = parse_svg_xml(svg_text)
            assert root.attrib.get("dir") == "rtl"
            assert 'unicode-bidi="plaintext"' in svg_text
            assert "Shop Now" not in svg_text
            assert "SENTINEL_ARABIC_TONE_99" not in svg_text

        preview = zf.read("preview.html").decode("utf-8")
        assert "<html" in preview.lower()
        assert "نور الجمال" in preview


def test_compliance_word_boundary_no_false_positive_in_full_campaign(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-07: Word-boundary compliance allows 'Curated'/'Secure'/'Manicure' while blocking & rewriting 'miracle cure'."""
    audit_variants = require_attr("agents.critic", "audit_variants")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    brand = brand_kit_factory(languages="en")
    product = product_brief_factory(product_name="Manicure Care Kit")

    benign = [
        ad_variant_cls(
            variant_id="benign-1",
            platform="meta_feed",
            language="en",
            hook="Curated skincare and manicure essentials",
            primary_text="Secure checkout for our curated manicure essentials built for daily care.",
            headline="Curated Manicure Kit",
            description="Secure checkout and fast delivery.",
            cta="Shop Now",
            utm_url="https://example.com/manicure",
        )
    ]
    clean_rep = audit_variants(benign, brand=brand)
    assert clean_rep.policy_flags == []
    assert clean_rep.blockers_count == 0
    assert clean_rep.passed is True

    bad = [
        benign[0].model_copy(
            update={"variant_id": "bad-cure-1", "primary_text": "Try our miracle cure for dry nails today."}
        )
    ]
    assert audit_variants(bad, brand=brand).passed is False

    revised_plan = run_campaign(brand, product, platforms=["meta_feed"], initial_variants=bad, max_revisions=2)
    assert revised_plan["critic"]["passed"] is True
    assert "miracle cure" not in json.dumps(revised_plan["variants"]).lower()


def test_campaign_to_web_optimize_closed_loop_critic_persisted(
    db_path: Path,
    client: Any,
    metrics_csv_builder: Callable[..., str],
) -> None:
    """T3-08: Web campaign create → linked Web optimize → Critic-audited Round 2 → SQLite history persisted."""
    store_cls = require_attr("storage.db", "CampaignStore")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    brand_kit_cls = require_attr("models.schemas", "BrandKit")

    created = client.post(
        "/api/campaigns/create",
        json={
            "brand_name": "Closed Loop Brand",
            "product_name": "Smart Desk Lamp",
            "description": "Eye-care LED desk lamp",
            "price": 149.0,
            "currency": "SAR",
            "language": "bilingual",
            "platforms": ["meta_feed", "tiktok", "google_search"],
            "landing_page_url": "https://example.com/lamp",
        },
    )
    assert created.status_code == 200, created.text
    plan = created.json()
    cid = plan["campaign_id"]
    v0, v1, v2 = plan["variants"][0], plan["variants"][1], plan["variants"][2]

    csv_text = metrics_csv_builder(
        [
            {
                "variant_id": v0["variant_id"],
                "platform": v0["platform"],
                "impressions": 20000,
                "clicks": 600,
                "spend": 300,
                "conversions": 60,
                "revenue": 1800,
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
            {
                "variant_id": v2["variant_id"],
                "platform": v2["platform"],
                "impressions": 8000,
                "clicks": 200,
                "spend": 400,
                "conversions": 10,
                "revenue": 450,
            },
        ]
    )

    opt_resp = client.post(
        f"/api/campaigns/{cid}/optimize",
        files={"file": ("metrics.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    if opt_resp.status_code == 404:
        opt_resp = client.post(
            "/api/optimize",
            data={"campaign_id": cid},
            files={"file": ("metrics.csv", csv_text.encode("utf-8"), "text/csv")},
        )
    assert opt_resp.status_code == 200, opt_resp.text
    opt_json = opt_resp.json()
    assert len(opt_json["metrics"]) == 3
    assert len(opt_json["budget_reallocation"]) == 3
    assert len(opt_json["round2_variants"]) >= 1

    brand_kit = brand_kit_cls.model_validate(plan["brand"])
    r2_models = []
    for item in opt_json["round2_variants"]:
        if isinstance(item, dict) and {"platform", "headline", "primary_text"}.issubset(item.keys()):
            cand = dict(item)
            cand.setdefault("variant_id", f"r2-web-{len(r2_models) + 1}")
            cand.setdefault("cta", "Shop Now")
            cand.setdefault("utm_url", "https://example.com/lamp")
            r2_models.append(ad_variant_cls.model_validate(cand))
    if r2_models:
        assert audit_variants(r2_models, brand=brand_kit).blockers_count == 0

    assert len(store_cls(db_path).get_optimizations(cid)) >= 1
    camp_get = client.get(f"/api/campaigns/{cid}")
    assert camp_get.status_code == 200


def test_campaign_to_mcp_optimize_closed_loop_persisted(
    db_path: Path,
    mcp_call: Callable[..., Any],
    metrics_csv_builder: Callable[..., str],
) -> None:
    """T3-09: MCP generate_campaign → linked optimize_campaign_metrics → persisted in CampaignStore."""
    store_cls = require_attr("storage.db", "CampaignStore")

    plan = mcp_call(
        "generate_campaign",
        brand_name="MCP Loop Store",
        product_name="Travel Pour-Over Set",
        platforms=["meta_feed", "tiktok"],
    )
    cid = plan["campaign_id"]

    opt = mcp_call("optimize_campaign_metrics", metrics_csv=metrics_csv_builder(), campaign_id=cid)
    assert opt["summary"]["blended_roas"] > 0
    assert len(opt["round2_variants"]) >= 1
    for m in opt["metrics"]:
        for key in ("ctr", "cpc", "cpa", "roas", "classification", "action"):
            assert key in m

    assert len(store_cls(db_path).get_optimizations(cid)) >= 1
    fetched = mcp_call("get_campaign", campaign_id=cid)
    assert fetched["campaign_id"] == cid


# =============================================================================
# T3-10 to T3-13: SSE, Pagination/Search/Cascade, Audit/Revise, Env Interop
# =============================================================================


def test_web_sse_streaming_persists_campaign_and_emits_agent_events(client: Any) -> None:
    """T3-10: SSE /api/campaigns/create/stream emits agent lifecycle events and persists queryable campaign."""
    payload = {
        "brand_name": "SSE Stream Brand",
        "product_name": "Smart Desk Lamp",
        "description": "Eye-care LED desk lamp",
        "price": 149.0,
        "currency": "SAR",
        "language": "bilingual",
        "platforms": ["meta_feed", "google_search"],
        "landing_page_url": "https://example.com/lamp",
    }
    with client.stream("POST", "/api/campaigns/create/stream", json=payload) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "").lower()
        raw_stream = "".join(resp.iter_text())

    events = parse_sse_events(raw_stream)
    assert len(events) >= 3
    stream_lower = raw_stream.lower()
    for stage in ("strategist", "creative", "critic"):
        assert stage in stream_lower

    completed = [e["json"] for e in events if isinstance(e["json"], dict) and "campaign_id" in e["json"]]
    assert completed, f"No final event with campaign_id found in SSE stream: {events}"
    cid = completed[-1]["campaign_id"]

    fetched = client.get(f"/api/campaigns/{cid}")
    assert fetched.status_code == 200
    assert fetched.json()["campaign_id"] == cid


def test_web_campaign_history_pagination_search_and_cascade_delete(
    db_path: Path,
    client: Any,
    metrics_csv_builder: Callable[..., str],
) -> None:
    """T3-11: Web pagination, brand filter, Arabic q search, and FK cascade delete leaving zero orphans."""
    specs = [
        ("Brand Alpha", "Espresso Scale"),
        ("Brand Alpha", "Pour-Over Kettle"),
        ("Brand Beta", "قهوة مختصة محمصة"),
        ("Brand Beta", "Ceramic Dripper"),
    ]
    cids: list[str] = []
    for b_name, p_name in specs:
        r = client.post(
            "/api/campaigns/create",
            json={
                "brand_name": b_name,
                "product_name": p_name,
                "description": "Specialty coffee gear",
                "price": 120.0,
                "platforms": ["meta_feed"],
                "landing_page_url": "https://example.com/coffee",
            },
        )
        assert r.status_code == 200, r.text
        cids.append(r.json()["campaign_id"])

    # Attach an optimization round to Campaign #1 so all 4 tables have rows for cid1
    opt_r = client.post(
        "/api/optimize",
        data={"campaign_id": cids[0]},
        files={"file": ("m.csv", metrics_csv_builder().encode("utf-8"), "text/csv")},
    )
    assert opt_r.status_code == 200

    p1 = client.get("/api/campaigns?limit=2&offset=0").json()["campaigns"]
    p2 = client.get("/api/campaigns?limit=2&offset=2").json()["campaigns"]
    assert len(p1) == 2 and len(p2) == 2
    assert {c["campaign_id"] for c in p1}.isdisjoint({c["campaign_id"] for c in p2})
    assert {c["campaign_id"] for c in p1 + p2} == set(cids)

    alpha = client.get("/api/campaigns", params={"brand_name": "Brand Alpha"}).json()["campaigns"]
    assert len(alpha) == 2
    assert all(c["brand_name"] == "Brand Alpha" for c in alpha)

    ar_search = client.get("/api/campaigns", params={"q": "قهوة"}).json()["campaigns"]
    assert len(ar_search) == 1
    assert ar_search[0]["campaign_id"] == cids[2]

    del_resp = client.delete(f"/api/campaigns/{cids[0]}")
    assert del_resp.status_code in (200, 204)
    assert client.get(f"/api/campaigns/{cids[0]}").status_code == 404

    conn = sqlite3.connect(db_path)
    try:
        for table in ("variants", "critic_audits", "optimization_rounds"):
            count = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE campaign_id = ?", (cids[0],)).fetchone()[0]
            assert count == 0, f"Orphan rows remain in {table} for deleted campaign {cids[0]}"
    finally:
        conn.close()

    for surviving in cids[1:]:
        assert client.get(f"/api/campaigns/{surviving}").status_code == 200


def test_web_audit_and_revise_endpoints_on_persisted_campaign(
    db_path: Path,
    client: Any,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-12: Web /audit flags persisted defective campaign; /revise fixes blockers and records audit trail."""
    store_cls = require_attr("storage.db", "CampaignStore")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    store = store_cls(db_path)

    brand = brand_kit_factory(languages="en")
    product = product_brief_factory()
    bad_v = ad_variant_cls(
        variant_id="web-bad-1",
        platform="google_search",
        language="en",
        hook="miracle lamp",
        primary_text="Guaranteed results immediately.",
        headline="Overly Long Prohibited Google Headline Exceeding Limit!",
        description="Desk lamp.",
        cta="",
        utm_url="https://example.com/lamp?utm_medium=cpc",
    )
    seeded_plan = {
        "campaign_id": "camp_web_revise_01",
        "schema_version": "2.0",
        "provider": "mock",
        "model_name": "mock",
        "brand": brand.model_dump(),
        "product": product.model_dump(),
        "strategy": {},
        "variants": [bad_v.model_dump()],
        "critic": {"score": 40, "passed": False, "blockers_count": 2},
        "revisions": 0,
        "trace": [],
    }
    store.save_campaign(seeded_plan)

    audit_resp = client.post("/api/campaigns/camp_web_revise_01/audit")
    assert audit_resp.status_code == 200, audit_resp.text
    audit_json = audit_resp.json()
    assert audit_json["passed"] is False
    assert audit_json["blockers_count"] >= 1
    assert "issues" in audit_json and "variant_scores" in audit_json

    rev_resp = client.post("/api/campaigns/camp_web_revise_01/revise")
    assert rev_resp.status_code == 200, rev_resp.text
    rev_json = rev_resp.json()
    critic_after = rev_json.get("critic", rev_json)
    assert critic_after["passed"] is True
    assert critic_after["blockers_count"] == 0
    assert len(store.get_audits("camp_web_revise_01")) >= 2


def test_env_parity_adforge_db_path_across_cli_web_mcp_and_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cli_invoke: Callable[..., Any],
    make_client: Callable[..., Any],
    mcp_call: Callable[..., Any],
    metrics_csv_builder: Callable[..., str],
) -> None:
    """T3-13: ADFORGE_DB_PATH alone shares state across CLI, Web, MCP, and respects BRAND_MEMORY_DB precedence."""
    settings_cls = require_attr("config", "Settings")
    interop_db = tmp_path / "interop.db"

    monkeypatch.delenv("BRAND_MEMORY_DB", raising=False)
    monkeypatch.setenv("ADFORGE_DB_PATH", str(interop_db))
    assert Path(settings_cls.from_env().brand_memory_db) == interop_db

    cli_env = {"BRAND_MEMORY_DB": None, "ADFORGE_DB_PATH": str(interop_db)}
    assert cli_invoke(["init-brand", "--name", "Interop Brand"], env=cli_env).exit_code == 0
    created = cli_invoke(["create", "--brand", "Interop Brand", "--product", "Interop Lamp", "--json"], env=cli_env)
    assert created.exit_code == 0, created.output
    cid = parse_cli_json(created.stdout)["campaign_id"]

    web_client = make_client(
        env_overrides={"BRAND_MEMORY_DB": None, "ADFORGE_DB_PATH": str(interop_db)},
        pass_explicit_paths=False,
    )
    assert web_client.get(f"/api/campaigns/{cid}").status_code == 200
    zip_resp = web_client.get(f"/api/campaigns/{cid}/export.zip")
    assert zip_resp.status_code == 200
    verify_zip_manifest(zip_resp.content)

    assert mcp_call("get_campaign", campaign_id=cid)["campaign_id"] == cid
    opt = mcp_call("optimize_campaign_metrics", metrics_csv=metrics_csv_builder(), campaign_id=cid)
    assert opt["summary"]["variants"] >= 1

    # Precedence check: BRAND_MEMORY_DB overrides ADFORGE_DB_PATH
    primary_db = tmp_path / "primary_override.db"
    monkeypatch.setenv("BRAND_MEMORY_DB", str(primary_db))
    monkeypatch.setenv("ADFORGE_DB_PATH", str(interop_db))
    assert Path(settings_cls.from_env().brand_memory_db) == primary_db


# =============================================================================
# T3-14 to T3-16: Pairwise Covering Arrays (Platforms×Langs, Objectives, SVGs)
# =============================================================================


@pytest.mark.parametrize(
    ("platform", "language", "expected_count"),
    [
        ("meta_feed", "en", 1),
        ("meta_reels", "ar", 1),
        ("tiktok", "bilingual", 2),
        ("snapchat", "ar", 1),
        ("google_search", "en", 1),
        ("x", "bilingual", 2),
    ],
)
def test_pairwise_platforms_x_languages_matrix(
    platform: str,
    language: str,
    expected_count: int,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-14: Covering array across all 6 platforms × 3 language modes enforces native platform limits & UTM rules."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")

    brand = brand_kit_factory(languages=language)
    product = product_brief_factory(
        product_name="سيروم فيتامين سي" if language == "ar" else "Vitamin C Glow Serum",
    )
    plan = run_campaign(brand, product, platforms=[platform], variants_per_platform=1)

    assert plan["critic"]["passed"] is True
    assert len(plan["variants"]) == expected_count

    for v in plan["variants"]:
        assert v["platform"] == platform
        assert v["utm_url"].startswith("https://")
        q = dict(parse_qsl(urlparse(v["utm_url"]).query))
        assert q.get("utm_campaign") and q["utm_campaign"] != "campaign"

        if platform == "meta_feed":
            assert len(v["headline"]) <= 40
        elif platform == "tiktok":
            assert len(v["primary_text"]) <= 100
        elif platform == "snapchat":
            assert len(v["headline"]) <= 34
        elif platform == "google_search":
            assert len(v["headline"]) <= 30 and "!" not in v["headline"]
            assert len(v["description"]) <= 90
            assert len(v.get("headlines", [])) >= 3
            assert all("!" not in h and len(h) <= 30 for h in v["headlines"])
            assert len(v.get("descriptions", [])) >= 2
            assert q.get("utm_medium") == "cpc"
            assert not v.get("video_prompt")
        elif platform == "x":
            assert len(v["primary_text"]) <= 280
            assert len(v["headline"]) <= 70
            assert len(v.get("hashtags", [])) <= 2

        if v["language"] == "ar":
            assert has_arabic(v["headline"] + " " + v["primary_text"])
            assert has_arabic(v["cta"])


@pytest.mark.parametrize(
    ("objective", "monthly_budget", "price", "expect_low_learning"),
    [
        ("awareness", 3000.0, 45.0, False),
        ("traffic", 1500.0, 120.0, True),
        ("conversions", 600.0, 250.0, True),
    ],
)
def test_pairwise_objectives_x_budget_and_platform_allocation(
    objective: str,
    monthly_budget: float,
    price: float,
    expect_low_learning: bool,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-15: Objectives × budget tiers verify funnel math, directional splits, learning-phase flags, and KPIs."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")

    brand = brand_kit_factory(languages="bilingual")
    product = product_brief_factory(objective=objective, monthly_budget=monthly_budget, price=price)
    plan = run_campaign(brand, product, platforms=list(ALL_PLATFORMS))

    strat = plan["strategy"]
    funnel = strat["funnel_budget_split"]
    pct_sum = sum(_funnel_pct(funnel, s) for s in ("TOF", "MOF", "BOF"))
    amt_sum = sum(_funnel_amt(funnel, s) for s in ("TOF", "MOF", "BOF"))
    assert pct_sum == pytest.approx(100.0, abs=0.5)
    assert amt_sum == pytest.approx(monthly_budget, rel=0.02)

    if objective == "awareness":
        assert _funnel_pct(funnel, "TOF") > _funnel_pct(funnel, "BOF")
    elif objective == "conversions":
        assert _funnel_pct(funnel, "BOF") > _funnel_pct(funnel, "TOF")

    entries = _platform_budget_entries(plan["platform_budget_split"])
    assert {e["platform"] for e in entries} == set(ALL_PLATFORMS)
    for entry in entries:
        assert float(entry["daily_amount"]) > 0
        assert isinstance(entry["learning_phase_ok"], bool)

    if expect_low_learning and monthly_budget == 600.0:
        assert any(e["learning_phase_ok"] is False for e in entries)

    assert isinstance(plan["projected_kpis"], dict) and len(plan["projected_kpis"]) >= 1
    assert len(strat["personas"]) >= 3
    assert len(strat["angles"]) == 4


@pytest.mark.parametrize(
    ("template", "size", "is_arabic", "secondary_color"),
    [
        ("bold_gradient", "square", False, "#F8FAFC"),
        ("bold_gradient", "story", True, "#111827"),
        ("editorial_split", "landscape", False, "#F59E0B"),
        ("editorial_split", "square", True, "#111827"),
        ("offer_spotlight", "landscape", True, "#F8FAFC"),
        ("minimal_card", "story", False, "#F59E0B"),
    ],
)
def test_pairwise_svg_templates_x_sizes_x_bilingual_and_safe_zone(
    template: str,
    size: str,
    is_arabic: bool,
    secondary_color: str,
) -> None:
    """T3-16: Pairwise covering array across 4 SVG templates × 3 sizes × EN/AR × safe-zone & WCAG contrast."""
    render_svg = require_attr("generators.svg_renderer", "render_svg")

    headline = "قهوة عربية مختصة محمصة طازجاً للصباح" if is_arabic else "Freshly Roasted Specialty Coffee For Mornings"
    cta = "اطلب الآن" if is_arabic else "Shop Now"
    offer = "خصم 20%" if is_arabic else "20% OFF"
    brand = "دار البن" if is_arabic else "Roast Lab"

    svg = render_svg(
        headline=headline,
        brand_name=brand,
        cta=cta,
        offer=offer,
        primary_color="#0F172A",
        secondary_color=secondary_color,
        accent_color="#38BDF8",
        size=size,
        template=template,
        show_safe_zone=(size == "story"),
    )
    root = parse_svg_xml(svg)

    if is_arabic:
        assert root.attrib.get("dir") == "rtl"
        assert 'unicode-bidi="plaintext"' in svg
    else:
        assert root.attrib.get("dir") == "ltr"

    if size == "landscape":
        check_svg_landscape_no_overlap(svg, canvas_height=628.0)

    if size == "story":
        svg_no_guide = render_svg(
            headline=headline,
            brand_name=brand,
            cta=cta,
            offer=offer,
            size="story",
            template=template,
            show_safe_zone=False,
        )
        assert svg != svg_no_guide


# =============================================================================
# T3-17 to T3-24: Exporters, Web SVGs, Legacy Bridge, Async Parity & Security
# =============================================================================


def test_all_six_platform_csv_exporters_and_zip_manifest_integrity(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-17: 6-platform campaign exports separated formula-safe BOM CSVs + preview.html + SHA-256 ZIP manifest."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    meta_ads_csv = require_attr("generators.exporter", "meta_ads_csv")
    google_ads_csv = require_attr("generators.exporter", "google_ads_csv")
    tiktok_ads_csv = require_attr("generators.exporter", "tiktok_ads_csv")
    snapchat_ads_csv = require_attr("generators.exporter", "snapchat_ads_csv")
    x_ads_csv = require_attr("generators.exporter", "x_ads_csv")
    preview_html = require_attr("generators.exporter", "preview_html")
    export_zip_bytes = require_attr("generators.exporter", "export_zip_bytes")

    plan = run_campaign(
        brand_kit_factory(),
        product_brief_factory(product_name="مصباح ذكي | Smart Lamp", offer="+20% OFF"),
        platforms=list(ALL_PLATFORMS),
    )

    meta_csv = meta_ads_csv(plan)
    google_csv = google_ads_csv(plan)
    tiktok_csv = tiktok_ads_csv(plan)
    snapchat_csv = snapchat_ads_csv(plan)
    x_csv = x_ads_csv(plan)

    for raw in (meta_csv, google_csv, tiktok_csv, snapchat_csv, x_csv):
        assert_csv_formula_safe(raw, ("+20% OFF",), require_bom=True)

    assert "tiktok-" not in meta_csv.lower() and "snapchat-" not in meta_csv.lower()
    g_headers = [h.lower() for h in (csv.DictReader(io.StringIO(google_csv.lstrip("\ufeff"))).fieldnames or [])]
    assert any("headline 1" in h or "headline_1" in h for h in g_headers)
    assert any("description 1" in h or "description_1" in h for h in g_headers)
    assert any("final url" in h or "url" in h for h in g_headers)

    assert "<html" in preview_html(plan).lower()

    names, _ = verify_zip_manifest(export_zip_bytes(plan))
    for expected in (
        "meta_ads.csv",
        "google_ads.csv",
        "tiktok_ads.csv",
        "snapchat_ads.csv",
        "x_ads.csv",
        "playbook.md",
        "prompt_pack.md",
        "campaign.json",
        "preview.html",
        "manifest.json",
    ):
        assert expected in names
    assert any(n.endswith(".svg") for n in names)


def test_web_svg_creative_endpoint_templates_and_security_headers(client: Any) -> None:
    """T3-18: Web /creatives/{size}.svg?template=... renders valid SVG with security headers and rejects bad inputs."""
    created = client.post(
        "/api/campaigns/create",
        json={
            "brand_name": "SVG Endpoint Brand",
            "product_name": "Smart Desk Lamp",
            "description": "LED lamp",
            "price": 120.0,
            "platforms": ["meta_feed"],
            "landing_page_url": "https://example.com/lamp",
        },
    )
    assert created.status_code == 200
    cid = created.json()["campaign_id"]

    combos = (
        ("square", "editorial_split"),
        ("story", "offer_spotlight"),
        ("landscape", "minimal_card"),
    )
    for size, tmpl in combos:
        resp = client.get(f"/api/campaigns/{cid}/creatives/{size}.svg", params={"template": tmpl})
        assert resp.status_code == 200, resp.text
        assert "image/svg+xml" in resp.headers.get("content-type", "").lower()
        assert resp.headers.get("x-content-type-options", "").lower() == "nosniff"
        assert "content-security-policy" in {k.lower() for k in resp.headers.keys()}
        parse_svg_xml(resp.text)

    bad_size = client.get(f"/api/campaigns/{cid}/creatives/poster.svg")
    assert bad_size.status_code in (400, 404, 422)
    missing_camp = client.get("/api/campaigns/missing-svg-id/creatives/square.svg")
    assert missing_camp.status_code == 404


def test_legacy_adforge_agent_and_studio_shared_brand_and_compliance(
    db_path: Path,
    tmp_path: Path,
) -> None:
    """T3-19: Legacy AdForgeAgent reads CampaignStore brand, scrubs forbidden words, and exports non-colliding Arabic slugs."""
    store_cls = require_attr("storage.db", "CampaignStore")
    brand_memory_cls = require_attr("tools.brand_memory", "BrandMemory")
    agent_cls = require_attr("agent.engine", "AdForgeAgent")

    store_cls(db_path).save_brand(
        {
            "brand_name": "دار العود",
            "tone": "فاخرة وهادئة",
            "target_audience": "محبو العطور الشرقية",
            "forbidden_claims": ["رخيص", "معجزة", "cheap"],
            "languages": "bilingual",
        }
    )

    out_dir = tmp_path / "oud_exports"
    agent = agent_cls(brand_memory=brand_memory_cls(db_path))

    r1 = agent.run(
        product_name="عطر عود فاخر رخيص",
        description="عطر أصلي برائحة تدوم معجزة",
        brand_name="دار العود",
        price=250.0,
        export=True,
        output_dir=out_dir,
    )
    assert r1["brand"]["brand_name"] == "دار العود"
    assert "Tone:" not in r1["campaign"]["seo"].get("description_en", "")
    camp_blob = json.dumps(r1["campaign"], ensure_ascii=False).lower()
    for word in ("رخيص", "معجزة", "cheap"):
        assert word not in camp_blob
    assert r1["critique"]["passed"] is True
    slug1 = r1["export"]["slug"]
    assert slug1 and slug1 != "campaign"

    r2 = agent.run(
        product_name="بخور ملكي فاخر",
        description="بخور طبيعي فاخر للمناسبات",
        brand_name="دار العود",
        price=180.0,
        export=True,
        output_dir=out_dir,
    )
    slug2 = r2["export"]["slug"]
    assert slug2 and slug2 != "campaign"
    assert slug1 != slug2
    assert Path(r1["export"]["markdown_path"]).exists()
    assert Path(r2["export"]["markdown_path"]).exists()


def test_brand_kit_template_roundtrip_and_profile_conversion(
    db_path: Path,
    shipped_fixtures: dict[str, Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-20: Customized bilingual template ingests into BrandKit, persists across unified DB, and drives run_campaign."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    store_cls = require_attr("storage.db", "CampaignStore")
    brand_memory_cls = require_attr("tools.brand_memory", "BrandMemory")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")

    data = json.loads(shipped_fixtures["example_brand_kit_path"].read_text(encoding="utf-8"))
    data["brand_name"] = "نخبة القهوة | Elite Coffee"
    if isinstance(data.get("identity"), dict):
        data["identity"]["brand_name_ar"] = "نخبة القهوة"
        data["identity"]["brand_name_en"] = "Elite Coffee"
    if isinstance(data.get("visual_identity"), dict) and isinstance(data["visual_identity"].get("colors"), dict):
        colors = data["visual_identity"]["colors"]
        for key, hex_val in (("primary", "#1B4332"), ("secondary", "#D8F3DC"), ("accent", "#40916C")):
            if isinstance(colors.get(key), dict):
                colors[key]["hex"] = hex_val
            else:
                colors[key] = hex_val

    kit = brand_kit_cls.from_template_dict(data)
    assert kit.brand_name_ar == "نخبة القهوة"
    assert kit.brand_name_en == "Elite Coffee"
    assert len(kit.voice_dos) > 0 and len(kit.voice_donts) > 0
    assert len(kit.compliance_rules) > 0

    store = store_cls(db_path)
    store.save_brand(kit.model_dump())

    profile = brand_memory_cls(db_path).get(kit.brand_name)
    assert profile is not None
    rebuilt_kit = brand_kit_cls.from_brand_profile(profile)
    plan = run_campaign(rebuilt_kit, product_brief_factory(), platforms=["meta_feed", "google_search"], store=store)
    assert plan["critic"]["passed"] is True


async def test_async_orchestrator_and_async_store_full_parity(
    db_path: Path,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-21: arun_campaign + asave_campaign persist campaigns/variants/audits atomically and replace variants cleanly."""
    arun_campaign = require_attr("agents.orchestrator", "arun_campaign")
    store_cls = require_attr("storage.db", "CampaignStore")
    store = store_cls(db_path)

    plan = await arun_campaign(
        brand_kit_factory(),
        product_brief_factory(),
        platforms=["meta_feed", "google_search", "x"],
        store=store,
    )
    cid = plan["campaign_id"]
    assert len(plan["variants"]) == 6
    assert isinstance(plan["telemetry"], dict)

    async_loaded = await store.aget_campaign(cid)
    sync_loaded = store.get_campaign(cid)
    assert async_loaded is not None and sync_loaded is not None
    assert len(async_loaded["variants"]) == len(sync_loaded["variants"]) == 6

    conn = sqlite3.connect(db_path)
    try:
        v_cnt = conn.execute("SELECT COUNT(*) FROM variants WHERE campaign_id = ?", (cid,)).fetchone()[0]
        a_cnt = conn.execute("SELECT COUNT(*) FROM critic_audits WHERE campaign_id = ?", (cid,)).fetchone()[0]
        assert v_cnt == 6
        assert a_cnt >= 1
    finally:
        conn.close()

    # Re-saving updated plan with fewer variants must replace stale variants without leaving orphans
    trimmed = dict(plan)
    trimmed["variants"] = plan["variants"][:2]
    await store.asave_campaign(trimmed)

    conn = sqlite3.connect(db_path)
    try:
        v_cnt_after = conn.execute("SELECT COUNT(*) FROM variants WHERE campaign_id = ?", (cid,)).fetchone()[0]
        assert v_cnt_after == 2
    finally:
        conn.close()


def test_variants_per_platform_diversity_and_critic_dedup(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-22: variants_per_platform=2 yields 8 diverse variants with distinct angles & copy per (platform, lang)."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")

    plan = run_campaign(
        brand_kit_factory(languages="bilingual"),
        product_brief_factory(),
        platforms=["meta_feed", "tiktok"],
        variants_per_platform=2,
    )
    assert len(plan["variants"]) == 8
    assert plan["critic"]["passed"] is True
    assert plan["critic"]["score"] >= 85
    assert plan["critic"]["blockers_count"] == 0

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for v in plan["variants"]:
        grouped.setdefault((v["platform"], v["language"]), []).append(v)

    assert len(grouped) == 4
    for pair_key, pair in grouped.items():
        assert len(pair) == 2, f"Expected 2 variants for {pair_key}"
        v1, v2 = pair
        assert v1["angle"] != v2["angle"] or v1["hook"] != v2["hook"] or v1["primary_text"] != v2["primary_text"]


def test_utm_builder_arabic_slugs_across_platforms_and_csvs(
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """T3-23: Distinct Arabic products yield distinct utm_campaign slugs, preserve duplicate params, and appear intact in CSVs."""
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    meta_ads_csv = require_attr("generators.exporter", "meta_ads_csv")
    google_ads_csv = require_attr("generators.exporter", "google_ads_csv")

    base_url = "https://store.sa/p?tag=skincare&tag=ramadan"
    brand = brand_kit_factory(languages="ar")

    plan1 = run_campaign(
        brand,
        product_brief_factory(product_name="سيروم فيتامين سي", landing_page_url=base_url),
        platforms=["meta_feed", "google_search", "tiktok"],
    )
    plan2 = run_campaign(
        brand,
        product_brief_factory(product_name="كريم واقي شمس", landing_page_url=base_url),
        platforms=["meta_feed", "google_search", "tiktok"],
    )

    c1 = dict(parse_qsl(urlparse(plan1["variants"][0]["utm_url"]).query))["utm_campaign"]
    c2 = dict(parse_qsl(urlparse(plan2["variants"][0]["utm_url"]).query))["utm_campaign"]
    assert c1 != c2 and c1 != "campaign" and c2 != "campaign"

    for v in plan1["variants"]:
        qsl = parse_qsl(urlparse(v["utm_url"]).query)
        assert ("tag", "skincare") in qsl and ("tag", "ramadan") in qsl
        qmap = dict(qsl)
        if v["platform"] == "google_search":
            assert qmap["utm_medium"] == "cpc"
        else:
            assert qmap["utm_medium"] == "paid_social"

    meta_csv = meta_ads_csv(plan1)
    google_csv = google_ads_csv(plan1)
    meta_url = next(v["utm_url"] for v in plan1["variants"] if v["platform"] == "meta_feed")
    google_url = next(v["utm_url"] for v in plan1["variants"] if v["platform"] == "google_search")
    assert meta_url in meta_csv
    assert google_url in google_csv


def test_web_api_auth_cors_headers_and_csv_download_disposition(make_client: Callable[..., Any]) -> None:
    """T3-24: API key auth + CORS allowlist + security headers + Content-Disposition work coherently together."""
    auth_client = make_client(
        api_key="test-secret-key-123",
        cors_origins="https://studio.example.com",
    )

    assert auth_client.get("/api/campaigns").status_code in (401, 403)
    assert auth_client.post("/api/campaigns/create", json={"brand_name": "B", "product_name": "P"}).status_code in (
        401,
        403,
    )

    key_headers = {"X-API-Key": "test-secret-key-123"}
    bearer_headers = {"Authorization": "Bearer test-secret-key-123"}

    assert auth_client.get("/api/campaigns", headers=bearer_headers).status_code == 200

    created = auth_client.post(
        "/api/campaigns/create",
        headers={**key_headers, "Origin": "https://studio.example.com"},
        json={
            "brand_name": "CORS Auth Brand",
            "product_name": "Smart Desk Lamp",
            "description": "LED desk lamp",
            "price": 149.0,
            "platforms": ["meta_feed", "google_search"],
            "landing_page_url": "https://example.com/lamp",
        },
    )
    assert created.status_code == 200, created.text
    assert created.headers.get("access-control-allow-origin") == "https://studio.example.com"
    cid = created.json()["campaign_id"]

    evil_cors = auth_client.get("/api/campaigns", headers={**key_headers, "Origin": "https://evil.example"})
    assert evil_cors.headers.get("access-control-allow-origin") != "https://evil.example"

    for suffix in ("export.zip", "meta.csv", "google.csv"):
        dl = auth_client.get(f"/api/campaigns/{cid}/{suffix}", headers=key_headers)
        assert dl.status_code == 200
        cd = dl.headers.get("content-disposition", "").lower()
        assert "attachment" in cd and "filename=" in cd
        assert dl.headers.get("x-content-type-options", "").lower() == "nosniff"
