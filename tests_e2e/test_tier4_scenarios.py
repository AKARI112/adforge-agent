"""Tier 4 E2E Tests: 10 realistic multi-step MENA/GCC and global workflows (S01-S10)."""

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
    ALL_SVG_SIZES,
    EXAMPLES_DIR,
    assert_csv_formula_safe,
    has_arabic,
    parse_cli_json,
    parse_svg_xml,
    require_attr,
    verify_zip_manifest,
)

pytestmark = pytest.mark.tier4


def _funnel_pct(split: dict[str, Any], stage: str) -> float:
    val = split[stage]
    return float(val.get("percent", val.get("pct", 0.0))) if isinstance(val, dict) else float(val)


def _extract_resource_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, (bytes, bytearray)):
        return result.decode("utf-8")
    if isinstance(result, list):
        return "\n".join(
            str(getattr(item, "content", getattr(item, "text", item))) for item in result
        )
    return str(getattr(result, "content", getattr(result, "text", result)))


def test_scenario_01_saudi_skincare_launch_arabic_rtl_sfda(
    db_path: Path,
    exports_dir: Path,
) -> None:
    """S01: Riyadh D2C skincare launch (SAR, AR RTL, SFDA claims gate, 9:16 safe-zone SVGs, ZIP manifest)."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    product_brief_cls = require_attr("models.schemas", "ProductBrief")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    store_cls = require_attr("storage.db", "CampaignStore")
    audit_variants = require_attr("agents.critic", "audit_variants")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    normalize_arabic = require_attr("agents.compliance", "normalize_arabic")
    render_svg = require_attr("generators.svg_renderer", "render_svg")
    export_bundle_zip = require_attr("generators.exporter", "export_bundle_zip")

    sfda_banned = [
        "يشفي",
        "علاج نهائي",
        "فعّال 100%",
        "تبييض فوري",
        "نتائج مضمونة",
        "بدون أي آثار جانبية",
    ]
    brand = brand_kit_cls(
        brand_name="نور الرياض للعناية",
        tone="SENTINEL_KSA_TONE_42",
        target_audience="النساء في السعودية والخليج المهتمات بالعناية اليومية بالبشرة",
        forbidden_claims=sfda_banned,
        primary_color="#1C1917",
        secondary_color="#D97706",
        accent_color="#10B981",
        languages="ar",
        target_markets=["SA", "AE", "KW"],
    )
    product = product_brief_cls(
        product_name="سيروم النياسيناميد والنضارة",
        description="سيروم لطيف مرطب وموحد لمظهر البشرة مناسب للاستخدام اليومي في أجواء الخليج",
        price=189.0,
        currency="SAR",
        unique_selling_points=["نياسيناميد 5% لطيف", "ترطيب خفيف سريع الامتصاص"],
        offer="خصم 20% لإطلاق المجموعة",
        discount_percent=20,
        landing_page_url="https://noor-riyadh.example.sa/niacinamide-serum",
        objective="conversions",
        monthly_budget=4500.0,
    )

    store = store_cls(db_path)
    store.save_brand(brand.model_dump())
    assert store.get_brand("نور الرياض للعناية") is not None

    # Step 2: SFDA compliance gate blocks & auto-revises diacritic/hamza medical claims
    draft = [
        ad_variant_cls(
            variant_id="sfda-draft-1",
            platform="snapchat",
            language="ar",
            hook="علاج نهائي وتبييض فوري",
            primary_text="جربي سيروم فعال 100% يمنحك نتائج مضمونة للبشرة.",
            headline="سيروم النضارة اليومي",
            description="توصيل سريع للرياض.",
            cta="اطلب الآن",
            utm_url="https://noor-riyadh.example.sa/niacinamide-serum?utm_source=snapchat",
        )
    ]
    pre_audit = audit_variants(draft, brand=brand)
    assert pre_audit.passed is False and pre_audit.blockers_count >= 1

    revised_plan = run_campaign(
        brand, product, platforms=["snapchat"], initial_variants=draft, max_revisions=2, store=store
    )
    assert revised_plan["revisions"] >= 1
    assert revised_plan["critic"]["passed"] is True
    assert revised_plan["critic"]["blockers_count"] == 0

    # Step 3-4: Full mobile-first GCC launch across Snapchat, TikTok, and Meta Reels
    launch_platforms = ["snapchat", "tiktok", "meta_reels"]
    plan = run_campaign(brand, product, platforms=launch_platforms, store=store)
    assert plan["critic"]["passed"] is True
    assert len(plan["variants"]) == 3

    norm_all = normalize_arabic(json.dumps(plan["variants"], ensure_ascii=False))
    for claim in sfda_banned:
        assert normalize_arabic(claim) not in norm_all

    for v in plan["variants"]:
        assert v["language"] == "ar"
        assert has_arabic(v["headline"] + " " + v["primary_text"])
        assert has_arabic(v["cta"])
        if v["platform"] == "snapchat":
            assert len(v["headline"]) <= 34
        if v["platform"] == "tiktok":
            assert len(v["primary_text"]) <= 100
        assert len(v.get("storyboard", [])) >= 3 or bool(v.get("video_prompt"))
        q = dict(parse_qsl(urlparse(v["utm_url"]).query))
        assert q.get("utm_medium") == "paid_social"
        assert q.get("utm_campaign") and q["utm_campaign"] != "campaign"

    # Step 5: 9:16 Story SVG with safe-zone guides, RTL bidi, localized CTA, zero tone leak
    story_svg = render_svg(
        headline=plan["variants"][0]["headline"],
        brand_name=brand.brand_name,
        cta=plan["variants"][0]["cta"],
        offer=product.offer,
        primary_color=brand.primary_color,
        secondary_color=brand.secondary_color,
        accent_color=brand.accent_color,
        size="story",
        show_safe_zone=True,
    )
    story_root = parse_svg_xml(story_svg)
    assert story_root.attrib.get("dir") == "rtl"
    assert 'unicode-bidi="plaintext"' in story_svg
    assert "Shop Now" not in story_svg
    assert "SENTINEL_KSA_TONE_42" not in story_svg

    # Step 6: Export full ZIP bundle & verify manifest SHA-256 and BOM CSVs
    zip_path = export_bundle_zip(plan, exports_dir)
    assert zip_path.exists()
    names, _ = verify_zip_manifest(zip_path.read_bytes())
    for required in ("manifest.json", "snapchat_ads.csv", "tiktok_ads.csv", "meta_ads.csv", "preview.html", "playbook.md"):
        assert required in names
    assert any(n.endswith(".svg") for n in names)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for csv_name in ("snapchat_ads.csv", "tiktok_ads.csv", "meta_ads.csv"):
            assert zf.read(csv_name).decode("utf-8").startswith("\ufeff")


def test_scenario_02_b2b_saas_launch_google_rsa_x_meta(exports_dir: Path) -> None:
    """S02: Global B2B SaaS launch comparing traffic vs conversions across Google RSA, X, and Meta Feed."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    product_brief_cls = require_attr("models.schemas", "ProductBrief")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    google_ads_csv = require_attr("generators.exporter", "google_ads_csv")
    x_ads_csv = require_attr("generators.exporter", "x_ads_csv")
    meta_ads_csv = require_attr("generators.exporter", "meta_ads_csv")
    export_bundle_zip = require_attr("generators.exporter", "export_bundle_zip")

    brand = brand_kit_cls(
        brand_name="CloudPulse Ops",
        tone="crisp technical executive",
        target_audience="VP Engineering and FinOps leads at cloud-native startups",
        forbidden_claims=["guaranteed ROI", "instant savings", "100% uptime"],
        primary_color="#0F172A",
        secondary_color="#3B82F6",
        accent_color="#22D3EE",
        languages="en",
        target_markets=["US", "UK", "DE"],
    )
    base_brief_kwargs = {
        "product_name": "CloudPulse FinOps Suite",
        "description": "Automated cloud spend visibility, anomaly alerts, and right-sizing recommendations.",
        "price": 299.0,
        "currency": "USD",
        "unique_selling_points": ["Multi-cloud cost anomaly alerts", "Kubernetes idle spend detection"],
        "offer": "14-day guided trial",
        "landing_page_url": "https://cloudpulse.io/finops?ref=launch",
        "monthly_budget": 6000.0,
    }
    platforms = ["google_search", "x", "meta_feed"]

    traffic_plan = run_campaign(
        brand,
        product_brief_cls(**base_brief_kwargs, objective="traffic"),
        platforms=platforms,
        variants_per_platform=2,
    )
    conv_plan = run_campaign(
        brand,
        product_brief_cls(**base_brief_kwargs, objective="conversions"),
        platforms=platforms,
        variants_per_platform=2,
    )

    assert traffic_plan["critic"]["passed"] is True
    assert conv_plan["critic"]["passed"] is True
    assert len(conv_plan["variants"]) == 6

    # Objective-driven strategy difference
    assert _funnel_pct(conv_plan["strategy"]["funnel_budget_split"], "BOF") >= _funnel_pct(
        traffic_plan["strategy"]["funnel_budget_split"], "BOF"
    )
    assert conv_plan["platform_budget_split"] and conv_plan["projected_kpis"]

    for v in conv_plan["variants"]:
        qsl = parse_qsl(urlparse(v["utm_url"]).query)
        qmap = dict(qsl)
        assert ("ref", "launch") in qsl
        if v["platform"] == "google_search":
            assert qmap["utm_medium"] == "cpc"
            assert len(v["headline"]) <= 30 and "!" not in v["headline"]
            assert len(v["description"]) <= 90
            assert len(v.get("headlines", [])) >= 3
            assert all("!" not in h and len(h) <= 30 for h in v["headlines"])
            assert len(v.get("descriptions", [])) >= 2
            assert not v.get("video_prompt")
        elif v["platform"] == "x":
            assert len(v["primary_text"]) <= 280
            assert len(v["headline"]) <= 70
            assert len(v.get("hashtags", [])) <= 2

    g_csv = google_ads_csv(conv_plan)
    x_csv = x_ads_csv(conv_plan)
    m_csv = meta_ads_csv(conv_plan)
    assert len(list(csv.DictReader(io.StringIO(g_csv.lstrip("\ufeff"))))) == 2
    assert len(list(csv.DictReader(io.StringIO(x_csv.lstrip("\ufeff"))))) == 2
    assert len(list(csv.DictReader(io.StringIO(m_csv.lstrip("\ufeff"))))) == 2
    assert "x-" not in g_csv.lower() and "meta_feed-" not in g_csv.lower()
    assert "google_search-" not in m_csv.lower()

    zip_path = export_bundle_zip(conv_plan, exports_dir)
    verify_zip_manifest(zip_path.read_bytes())


def test_scenario_03_full_closed_loop_bilingual_uae_luxury_lifecycle(
    db_path: Path,
    client: Any,
    metrics_csv_builder: Callable[..., str],
) -> None:
    """S03: Dubai luxury perfumery full Web lifecycle: Brand → 6-platform Create → Audit → ZIP SHA-256 → Optimize → DB History."""
    store_cls = require_attr("storage.db", "CampaignStore")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")
    brand_kit_cls = require_attr("models.schemas", "BrandKit")

    brand_resp = client.post(
        "/api/brand",
        json={
            "brand_name": "دار المسك | Dar Al Misk",
            "tone": "regal refined luxury",
            "target_audience": "UAE luxury fragrance buyers",
            "forbidden_words": ["cheap", "رخيص", "miracle"],
            "visual_style": "obsidian gold editorial",
            "language": "bilingual",
        },
    )
    assert brand_resp.status_code in (200, 201)

    created = client.post(
        "/api/campaigns/create",
        json={
            "brand_name": "دار المسك | Dar Al Misk",
            "product_name": "عود ملكي فاخر | Royal Oud Elixir",
            "description": "Hand-blended aged agarwood perfume crafted in Dubai",
            "price": 480.0,
            "currency": "AED",
            "offer": "15% VIP launch privilege",
            "language": "bilingual",
            "budget": 8000.0,
            "platforms": list(ALL_PLATFORMS),
            "landing_page_url": "https://daralmisk.example.ae/royal-oud",
        },
    )
    assert created.status_code == 200, created.text
    plan = created.json()
    cid = plan["campaign_id"]
    assert len(plan["variants"]) == 12
    assert plan["critic"]["passed"] is True
    assert plan["critic"]["score"] >= 85
    assert plan["critic"]["blockers_count"] == 0

    audit_resp = client.post(f"/api/campaigns/{cid}/audit")
    assert audit_resp.status_code == 200
    assert audit_resp.json()["passed"] is True
    assert len(audit_resp.json()["variant_scores"]) == 12

    zip_resp = client.get(f"/api/campaigns/{cid}/export.zip")
    assert zip_resp.status_code == 200
    names, _ = verify_zip_manifest(zip_resp.content)
    for req in ("manifest.json", "preview.html", "playbook.md", "prompt_pack.md", "campaign.json"):
        assert req in names
    with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
        preview = zf.read("preview.html").decode("utf-8")
        assert has_arabic(preview) and "Royal Oud" in preview
        assert "<script>alert" not in preview.lower()

    v0, v1, v2 = plan["variants"][0], plan["variants"][1], plan["variants"][2]
    csv_text = metrics_csv_builder(
        [
            {
                "variant_id": v0["variant_id"],
                "platform": v0["platform"],
                "impressions": 30000,
                "clicks": 1050,
                "spend": 600,
                "conversions": 90,
                "revenue": 4320,
            },
            {
                "variant_id": v1["variant_id"],
                "platform": v1["platform"],
                "impressions": 45000,
                "clicks": 200,
                "spend": 500,
                "conversions": 6,
                "revenue": 288,
            },
            {
                "variant_id": v2["variant_id"],
                "platform": v2["platform"],
                "impressions": 12000,
                "clicks": 240,
                "spend": 700,
                "conversions": 4,
                "revenue": 192,
            },
        ]
    )
    opt_resp = client.post(
        f"/api/campaigns/{cid}/optimize",
        files={"file": ("uae_metrics.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    if opt_resp.status_code == 404:
        opt_resp = client.post(
            "/api/optimize",
            data={"campaign_id": cid},
            files={"file": ("uae_metrics.csv", csv_text.encode("utf-8"), "text/csv")},
        )
    assert opt_resp.status_code == 200, opt_resp.text
    opt_json = opt_resp.json()
    assert opt_json["summary"]["blended_roas"] > 0
    actions = {r["action"] for r in opt_json["budget_reallocation"]}
    assert "scale" in actions
    assert len(opt_json["round2_variants"]) >= 1

    brand_kit = brand_kit_cls.model_validate(plan["brand"])
    r2_models = []
    for item in opt_json["round2_variants"]:
        if isinstance(item, dict) and {"platform", "headline", "primary_text"}.issubset(item.keys()):
            cand = dict(item)
            cand.setdefault("variant_id", f"uae-r2-{len(r2_models) + 1}")
            cand.setdefault("cta", "Shop Now")
            cand.setdefault("utm_url", "https://daralmisk.example.ae/royal-oud")
            r2_models.append(ad_variant_cls.model_validate(cand))
    if r2_models:
        assert audit_variants(r2_models, brand=brand_kit).blockers_count == 0

    store = store_cls(db_path)
    assert client.get(f"/api/campaigns/{cid}").status_code == 200
    assert len(store.get_audits(cid)) >= 2
    assert len(store.get_optimizations(cid)) >= 1


def test_scenario_04_shipped_placeholder_templates_workflow(
    db_path: Path,
    client: Any,
    shipped_fixtures: dict[str, Any],
) -> None:
    """S04: Shipped placeholder templates stay synced (INV-2/INV-7), ingest cleanly, run campaign, and optimize 297B CSV."""
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    product_brief_cls = require_attr("models.schemas", "ProductBrief")
    store_cls = require_attr("storage.db", "CampaignStore")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    optimize_csv_text = require_attr("agents.optimizer", "optimize_csv_text")

    root_data = json.loads(shipped_fixtures["root_brand_kit_path"].read_text(encoding="utf-8"))
    ex_data = json.loads(shipped_fixtures["example_brand_kit_path"].read_text(encoding="utf-8"))
    assert root_data == ex_data

    raw_kit = json.dumps(ex_data, ensure_ascii=False)
    assert "(اسم متجرك)" in raw_kit and "(Your Store Name)" in raw_kit

    brand = brand_kit_cls.from_template_dict(ex_data)
    assert brand.primary_color.startswith("#") and len(brand.primary_color) == 7
    assert len(brand.forbidden_claims) >= 5
    assert brand.brand_name_ar and brand.brand_name_en
    assert len(brand.voice_dos) > 0 and len(brand.compliance_rules) > 0

    brief_data = json.loads(shipped_fixtures["product_brief_path"].read_text(encoding="utf-8"))
    assert "(اسم منتجك)" in json.dumps(brief_data, ensure_ascii=False)
    assert "(Your Product Name)" in json.dumps(brief_data, ensure_ascii=False)
    brief = product_brief_cls(**brief_data)

    store = store_cls(db_path)
    plan = run_campaign(brand, brief, platforms=["meta_feed", "google_search"], store=store)
    assert plan["critic"]["passed"] is True
    assert plan["critic"]["blockers_count"] == 0
    assert store.get_campaign(plan["campaign_id"]) is not None

    sample_text = shipped_fixtures["sample_metrics_text"]
    py_opt = optimize_csv_text(sample_text, campaign_plan=plan)
    web_resp = client.post(
        "/api/optimize",
        files={"file": ("sample_metrics.csv", sample_text.encode("utf-8"), "text/csv")},
    )
    assert web_resp.status_code == 200, web_resp.text
    web_opt = web_resp.json()

    for res in (py_opt, web_opt):
        assert res["summary"]["variants"] == 5
        assert res["summary"]["total_spend"] == pytest.approx(1300.0)
        assert res["summary"]["total_revenue"] == pytest.approx(4300.0)
        by_id = {m["variant_id"]: m for m in res["metrics"]}
        assert by_id["meta_feed-en-1"]["classification"] == "winner"
        assert by_id["meta_reels-ar-2"]["classification"] == "winner"
        assert by_id["tiktok-en-3"]["classification"] == "fatigued"
        assert len(res["round2_variants"]) >= 1


def test_scenario_05_multi_brand_agency_workflow(
    db_path: Path,
    client: Any,
    metrics_csv_builder: Callable[..., str],
) -> None:
    """S05: Agency manages 3 EN/AR/Bilingual clients, pagination/filtering, brand upsert, and isolated cascade delete."""
    clients_cfg = [
        {
            "brand_name": "Apex Fitness Gear",
            "tone": "energetic athletic",
            "target_audience": "gym athletes",
            "forbidden_words": ["steroid", "miracle"],
            "visual_style": "high contrast",
            "language": "en",
        },
        {
            "brand_name": "أصالة البن السعودي",
            "tone": "أصيلة دافئة",
            "target_audience": "عشاق القهوة السعودية",
            "forbidden_words": ["رخيص", "معجزة"],
            "visual_style": "تراثي عصري",
            "language": "ar",
        },
        {
            "brand_name": "Lumina Home | لومينا هوم",
            "tone": "calm architectural",
            "target_audience": "modern homeowners",
            "forbidden_words": ["cheap", "رخيص"],
            "visual_style": "minimal warm",
            "language": "bilingual",
        },
    ]
    for cfg in clients_cfg:
        r = client.post("/api/brand", json=cfg)
        assert r.status_code in (200, 201), r.text

    listed_brands = client.get("/api/brands").json().get("brands", [])
    assert len(listed_brands) >= 3

    launches = [
        ("Apex Fitness Gear", "Adjustable Dumbbells Set", "en"),
        ("Apex Fitness Gear", "Grip Resistance Bands", "en"),
        ("أصالة البن السعودي", "قهوة البن الخولاني الفاخر", "ar"),
        ("Lumina Home | لومينا هوم", "Ceramic Table Lamp", "bilingual"),
    ]
    cids: list[str] = []
    for b_name, p_name, lang in launches:
        r = client.post(
            "/api/campaigns/create",
            json={
                "brand_name": b_name,
                "product_name": p_name,
                "description": "Client campaign launch product",
                "price": 199.0,
                "language": lang,
                "platforms": ["meta_feed"],
                "landing_page_url": "https://agency.example.com/item",
            },
        )
        assert r.status_code == 200, r.text
        cids.append(r.json()["campaign_id"])

    opt_r = client.post(
        "/api/optimize",
        data={"campaign_id": cids[0]},
        files={"file": ("apex.csv", metrics_csv_builder().encode("utf-8"), "text/csv")},
    )
    assert opt_r.status_code == 200

    p1 = client.get("/api/campaigns?limit=2&offset=0").json()["campaigns"]
    p2 = client.get("/api/campaigns?limit=2&offset=2").json()["campaigns"]
    assert len(p1) == 2 and len(p2) == 2
    assert {c["campaign_id"] for c in p1 + p2} == set(cids)

    apex_only = client.get("/api/campaigns", params={"brand_name": "Apex Fitness Gear"}).json()["campaigns"]
    assert len(apex_only) == 2

    ar_only = client.get("/api/campaigns", params={"q": "البن"}).json()["campaigns"]
    assert len(ar_only) == 1 and ar_only[0]["campaign_id"] == cids[2]

    # Upsert Client B brand without duplicates
    upd = client.post(
        "/api/brand",
        json={
            "brand_name": "أصالة البن السعودي",
            "tone": "فاخرة وهادئة ومحدثة",
            "target_audience": "عشاق القهوة السعودية",
            "forbidden_words": ["رخيص", "معجزة", "تخفيض وهمي"],
            "visual_style": "تراثي عصري",
            "language": "ar",
        },
    )
    assert upd.status_code in (200, 201)
    all_b = client.get("/api/brands").json().get("brands", [])
    assert sum(1 for b in all_b if b["brand_name"] == "أصالة البن السعودي") == 1

    # Delete Client A's first campaign and verify cascade isolation
    assert client.delete(f"/api/campaigns/{cids[0]}").status_code in (200, 204)
    assert client.get(f"/api/campaigns/{cids[0]}").status_code == 404

    conn = sqlite3.connect(db_path)
    try:
        for tbl in ("variants", "critic_audits", "optimization_rounds"):
            assert conn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE campaign_id = ?", (cids[0],)).fetchone()[0] == 0
    finally:
        conn.close()

    for survivor in cids[1:]:
        assert client.get(f"/api/campaigns/{survivor}/export.zip").status_code == 200


def test_scenario_06_cli_power_user_end_to_end_workflow(
    tmp_path: Path,
    db_path: Path,
    cli_invoke: Callable[..., Any],
    metrics_csv_builder: Callable[..., str],
) -> None:
    """S06: Chained terminal workflow covering brand save/list, create --brief --budget, campaigns, audit, SVG, export, iterate, doctor."""
    store_cls = require_attr("storage.db", "CampaignStore")

    assert (
        cli_invoke(
            [
                "brand",
                "save",
                "Gulf Roasters",
                "--tone",
                "warm artisan",
                "--audience",
                "specialty coffee lovers",
                "--forbidden",
                "cheap,miracle",
            ]
        ).exit_code
        == 0
    )

    b_list = cli_invoke(["brand", "list"])
    assert b_list.exit_code == 0 and "Gulf Roasters" in b_list.output

    brief_file = tmp_path / "brief.json"
    brief_file.write_text(
        json.dumps(
            {
                "product_name": "Single-Origin Arabica Beans",
                "description": "Medium-roast whole beans roasted weekly in Jeddah",
                "price": 89.0,
                "currency": "SAR",
                "unique_selling_points": ["Roasted weekly", "Traceable farms"],
                "offer": "Free grinder brush",
                "landing_page_url": "https://gulfroasters.example.sa/arabica",
                "objective": "conversions",
                "monthly_budget": 2400.0,
            }
        ),
        encoding="utf-8",
    )

    created = cli_invoke(
        [
            "create",
            "--brand",
            "Gulf Roasters",
            "--brief",
            str(brief_file),
            "--budget",
            "3200",
            "--platforms",
            "meta_feed,google_search,tiktok",
            "--json",
        ]
    )
    assert created.exit_code == 0, created.output
    plan = parse_cli_json(created.stdout)
    cid = plan["campaign_id"]
    assert float(plan["product"]["monthly_budget"]) == pytest.approx(3200.0)

    c_list = cli_invoke(["campaigns", "list"])
    assert c_list.exit_code == 0 and cid in c_list.output

    c_show = cli_invoke(["campaigns", "show", cid, "--json"])
    assert c_show.exit_code == 0 and parse_cli_json(c_show.stdout)["campaign_id"] == cid

    c_audit = cli_invoke(["audit", "--campaign", cid])
    assert c_audit.exit_code == 0

    svg_dir = tmp_path / "svgs"
    svg_dir.mkdir(parents=True, exist_ok=True)
    c_svg = cli_invoke(["render-svg", "--headline", "قهوة مختصة طازجة", "--out", str(svg_dir)])
    assert c_svg.exit_code == 0, c_svg.output
    svg_files = list(svg_dir.rglob("*.svg"))
    svg_content = svg_files[0].read_text(encoding="utf-8") if svg_files else c_svg.stdout
    assert parse_svg_xml(svg_content).attrib.get("dir") == "rtl"

    exp_dir = tmp_path / "exports"
    for fmt in ("zip", "meta-csv", "google-csv"):
        sub = exp_dir / fmt
        sub.mkdir(parents=True, exist_ok=True)
        r = cli_invoke(["export", "--campaign", cid, "--format", fmt, "--out", str(sub)])
        assert r.exit_code == 0, r.output
        assert len([p for p in sub.rglob("*") if p.is_file()]) >= 1

    metrics_file = tmp_path / "metrics.csv"
    metrics_file.write_text(metrics_csv_builder(), encoding="utf-8")
    c_iter = cli_invoke(["iterate", "--campaign", cid, "--metrics", str(metrics_file), "--json"])
    assert c_iter.exit_code == 0, c_iter.output
    assert len(store_cls(db_path).get_optimizations(cid)) >= 1

    c_doc = cli_invoke(["doctor"])
    assert c_doc.exit_code == 0
    assert "mock" in c_doc.output.lower()


async def test_scenario_07_mcp_agent_integration_end_to_end_workflow(
    db_path: Path,
    outputs_dir: Path,
    mcp_module: Any,
    mcp_call: Callable[..., Any],
    metrics_csv_builder: Callable[..., str],
) -> None:
    """S07: Chained FastMCP agent workflow covering Brand CRUD, Studio, Audit/Revise, SVG, Optimize, Legacy Export & Resources."""
    store_cls = require_attr("storage.db", "CampaignStore")

    mcp_call(
        "save_brand_profile",
        brand_name="MCP Horizon",
        tone="bold modern",
        target_audience="remote professionals",
        forbidden_words=["miracle", "guaranteed results"],
        visual_style="minimal tech",
        language="bilingual",
    )
    assert mcp_call("get_brand_profile", brand_name="MCP Horizon")["brand_name"] == "MCP Horizon"
    b_list = mcp_call("list_brands")
    b_items = b_list.get("brands", b_list) if isinstance(b_list, dict) else b_list
    assert any(b.get("brand_name") == "MCP Horizon" for b in b_items)

    plan = mcp_call(
        "generate_campaign",
        brand_name="MCP Horizon",
        product_name="Smart Desk Lamp",
        budget=2500.0,
        language="bilingual",
        platforms=["meta_feed", "google_search", "x"],
    )
    cid = plan["campaign_id"]
    assert plan["critic"]["passed"] is True
    assert len(plan["variants"]) == 6

    bad_variant = {
        "variant_id": "mcp-s7-bad",
        "platform": "google_search",
        "language": "en",
        "hook": "miracle lamp",
        "primary_text": "Guaranteed results for your desk",
        "headline": "This Google Search Headline Is Much Too Long!",
        "description": "Smart LED lighting.",
        "cta": "Shop Now",
        "utm_url": "https://example.com/lamp?utm_medium=cpc",
    }
    audit_bad = mcp_call("audit_ad_copy", variants=[bad_variant])
    assert audit_bad["passed"] is False and audit_bad["blockers_count"] >= 1
    assert len(audit_bad["policy_flags"]) >= 1 and len(audit_bad["char_limit_violations"]) >= 1

    rev = mcp_call("revise_ad_copy", variants=[bad_variant])
    rev_list = rev["variants"] if isinstance(rev, dict) and "variants" in rev else rev
    assert len(rev_list[0]["headline"]) <= 30
    assert "miracle" not in json.dumps(rev_list).lower()
    assert mcp_call("audit_ad_copy", variants=rev_list)["passed"] is True

    svgs = mcp_call("render_svg_creatives", headline="إضاءة ذكية لمكتبك", brand_name="MCP Horizon", offer="خصم 20%")
    for size in ALL_SVG_SIZES:
        assert parse_svg_xml(svgs[size]).attrib.get("dir") == "rtl"

    opt = mcp_call("optimize_campaign_metrics", metrics_csv=metrics_csv_builder(), campaign_id=cid)
    assert opt["summary"]["blended_roas"] > 0
    assert len(opt["round2_variants"]) >= 1
    assert len(store_cls(db_path).get_optimizations(cid)) >= 1

    c_list = mcp_call("list_campaigns")
    c_items = c_list.get("campaigns", c_list) if isinstance(c_list, dict) else c_list
    assert any(c.get("campaign_id") == cid for c in c_items)
    assert mcp_call("get_campaign", campaign_id=cid)["campaign_id"] == cid

    legacy_exp = mcp_call(
        "export_campaign_bundle",
        product_name="Smart Desk Lamp",
        description="Adjustable LED desk lamp",
    )
    assert Path(legacy_exp["markdown_path"]).exists()
    assert Path(legacy_exp["json_path"]).exists()
    assert outputs_dir.resolve() in Path(legacy_exp["markdown_path"]).resolve().parents

    brands_res = _extract_resource_text(await mcp_module.mcp.read_resource("adforge://brands"))
    camps_res = _extract_resource_text(await mcp_module.mcp.read_resource("adforge://campaigns"))
    assert "MCP Horizon" in brands_res
    assert cid in camps_res


def test_scenario_08_legacy_agent_and_studio_coexistence_workflow(
    db_path: Path,
    tmp_path: Path,
    exports_dir: Path,
) -> None:
    """S08: Legacy BrandMemory + AdForgeAgent dual Arabic exports coexist cleanly with Studio run_campaign on shared DB."""
    brand_memory_cls = require_attr("tools.brand_memory", "BrandMemory")
    brand_profile_cls = require_attr("tools.brand_memory", "BrandProfile")
    agent_cls = require_attr("agent.engine", "AdForgeAgent")
    store_cls = require_attr("storage.db", "CampaignStore")
    brand_kit_cls = require_attr("models.schemas", "BrandKit")
    product_brief_cls = require_attr("models.schemas", "ProductBrief")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    export_bundle_zip = require_attr("generators.exporter", "export_bundle_zip")

    memory = brand_memory_cls(db_path)
    profile = brand_profile_cls(
        brand_name="مذاق الخليج",
        tone="authentic warm",
        target_audience="عشاق الضيافة الخليجية",
        forbidden_words=["رخيص", "معجزة"],
        visual_style="warm gold heritage",
        language="bilingual",
    )
    memory.save(profile)

    legacy_out = tmp_path / "legacy_out"
    agent = agent_cls(brand_memory=memory)

    r1 = agent.run(
        product_name="تمر خلاص ملكي",
        description="تمر فاخر من الأحساء طازج يومياً",
        brand_name="مذاق الخليج",
        price=120.0,
        export=True,
        output_dir=legacy_out,
    )
    r2 = agent.run(
        product_name="قهوة عربية بالهيل",
        description="قهوة سعودية محمصة بالهيل الفاخر",
        brand_name="مذاق الخليج",
        price=95.0,
        export=True,
        output_dir=legacy_out,
    )

    for res in (r1, r2):
        for key in ("plan", "logs", "analysis", "campaign", "critique", "final", "export"):
            assert key in res
        assert "Tone:" not in res["campaign"]["seo"].get("description_en", "")
        camp_text = json.dumps(res["campaign"], ensure_ascii=False)
        assert "رخيص" not in camp_text and "معجزة" not in camp_text

    assert r1["export"]["slug"] != r2["export"]["slug"]
    assert r1["export"]["slug"] != "campaign" and r2["export"]["slug"] != "campaign"
    assert Path(r1["export"]["markdown_path"]).exists() and Path(r2["export"]["markdown_path"]).exists()
    assert Path(r1["export"]["json_path"]).exists() and Path(r2["export"]["json_path"]).exists()

    store = store_cls(db_path)
    unified_brand = store.get_brand("مذاق الخليج")
    assert unified_brand is not None

    kit = brand_kit_cls.from_brand_profile(profile)
    brief = product_brief_cls(
        product_name="تمر خلاص ملكي",
        description="تمر فاخر من الأحساء طازج يومياً",
        price=120.0,
        currency="SAR",
        landing_page_url="https://mazaq.example.sa/khalas-dates",
    )
    plan = run_campaign(kit, brief, platforms=["meta_feed", "snapchat"], store=store)
    assert plan["critic"]["passed"] is True
    assert store.get_campaign(plan["campaign_id"]) is not None
    zip_path = export_bundle_zip(plan, exports_dir)
    verify_zip_manifest(zip_path.read_bytes())


def test_scenario_09_production_security_hardened_deployment(make_client: Callable[..., Any]) -> None:
    """S09: Production-hardened FastAPI enforces auth, sanitizes XSS/formula payloads, and rejects LFI/413/422/traversal."""
    sec_client = make_client(
        api_key="prod-api-key-999",
        max_upload_bytes=4096,
        cors_origins="https://app.adforge.sa",
    )
    auth_headers = {"X-API-Key": "prod-api-key-999"}

    # 1. Auth enforcement while /health stays open
    assert sec_client.get("/health").status_code == 200
    assert sec_client.get("/api/brands").status_code in (401, 403)
    assert sec_client.get("/api/campaigns").status_code in (401, 403)
    assert sec_client.post("/api/campaigns/create", json={"brand_name": "B", "product_name": "P"}).status_code in (401, 403)
    assert sec_client.post("/api/optimize", files={"file": ("m.csv", b"a,b\n1,2\n", "text/csv")}).status_code in (401, 403)
    assert sec_client.post("/api/run", json={"product_name": "Lamp"}).status_code in (401, 403)

    # 2. Authorized creation with tricky XSS + formula + Arabic payload
    tricky_prod = '=SUM(1,1) "سيروم" <script>alert(1)</script>'
    created = sec_client.post(
        "/api/campaigns/create",
        headers=auth_headers,
        json={
            "brand_name": "حماية | SecureBrand",
            "product_name": tricky_prod,
            "description": "Gentle daily serum",
            "price": 150.0,
            "currency": "SAR",
            "offer": "+25% OFF",
            "primary_color": "#0F172A",
            "secondary_color": "#F59E0B",
            "accent_color": "#38BDF8",
            "platforms": ["meta_feed", "google_search"],
            "landing_page_url": "https://app.adforge.sa/serum",
        },
    )
    assert created.status_code == 200, created.text
    cid = created.json()["campaign_id"]

    # 3. Verify sanitized downloads & headers
    for dl_path in (f"/api/campaigns/{cid}/meta.csv", f"/api/campaigns/{cid}/google.csv"):
        r = sec_client.get(dl_path, headers=auth_headers)
        assert r.status_code == 200
        assert r.headers.get("x-content-type-options", "").lower() == "nosniff"
        assert "attachment" in r.headers.get("content-disposition", "").lower()
        assert_csv_formula_safe(r.content.decode("utf-8"), ("=SUM(1,1)", "+25% OFF"), require_bom=True)

    svg_r = sec_client.get(f"/api/campaigns/{cid}/creatives/square.svg", headers=auth_headers)
    assert svg_r.status_code == 200
    svg_root = parse_svg_xml(svg_r.text)
    assert "<script>" not in svg_r.text.lower()
    for elem in svg_root.iter():
        for attr in elem.attrib:
            assert not attr.lower().startswith("on")

    zip_r = sec_client.get(f"/api/campaigns/{cid}/export.zip", headers=auth_headers)
    assert zip_r.status_code == 200
    verify_zip_manifest(zip_r.content)
    with zipfile.ZipFile(io.BytesIO(zip_r.content), "r") as zf:
        preview = zf.read("preview.html").decode("utf-8")
        assert "<script>alert(1)</script>" not in preview

    # 4. Attack rejections: zero 500s, zero LFI
    for lfi_bytes in (b"/etc/passwd", str(EXAMPLES_DIR / "sample_metrics.csv").encode("utf-8")):
        r_lfi = sec_client.post("/api/optimize", headers=auth_headers, files={"file": ("p.csv", lfi_bytes, "text/csv")})
        assert r_lfi.status_code != 500 and "root:" not in r_lfi.text
        if r_lfi.status_code == 200:
            assert r_lfi.json()["summary"]["variants"] == 0

    oversize = b"variant_id,platform,impressions,clicks,spend,conversions,revenue\n" + (b"v,meta_feed,1,1,1,1,1\n" * 300)
    assert len(oversize) > 4096
    assert (
        sec_client.post("/api/optimize", headers=auth_headers, files={"file": ("big.csv", oversize, "text/csv")}).status_code
        == 413
    )

    assert (
        sec_client.post(
            "/api/optimize", headers=auth_headers, files={"file": ("bin.csv", b"\xff\xfe\x00\x80", "application/octet-stream")}
        ).status_code
        in (400, 422)
    )

    bad_hex_r = sec_client.post(
        "/api/campaigns/create",
        headers=auth_headers,
        json={
            "brand_name": "BadHex",
            "product_name": "Lamp",
            "primary_color": '" onload="alert(1)',
            "landing_page_url": "javascript:alert(1)",
        },
    )
    assert bad_hex_r.status_code == 422

    trav_r = sec_client.get("/api/campaigns/..%2F..%2Fetc%2Fpasswd/export.zip", headers=auth_headers)
    assert trav_r.status_code in (400, 404, 422)


def test_scenario_10_high_spend_fatigued_and_low_sample_optimization(
    db_path: Path,
    brand_kit_factory: Callable[..., Any],
    product_brief_factory: Callable[..., Any],
) -> None:
    """S10: Messy Excel BOM/currency/alias CSV with 5 cohorts computes blended KPIs, reallocates, audits Round 2, and persists."""
    store_cls = require_attr("storage.db", "CampaignStore")
    run_campaign = require_attr("agents.orchestrator", "run_campaign")
    optimize_csv_text = require_attr("agents.optimizer", "optimize_csv_text")
    audit_variants = require_attr("agents.critic", "audit_variants")
    ad_variant_cls = require_attr("models.schemas", "AdVariant")

    store = store_cls(db_path)
    brand = brand_kit_factory(brand_name="Aurora Coffee Systems", languages="bilingual")
    product = product_brief_factory(
        product_name="Aurora Espresso Machine",
        description="Dual-boiler PID espresso machine with commercial steam wand",
        price=899.0,
        currency="USD",
        monthly_budget=25000.0,
    )
    plan = run_campaign(brand, product, platforms=["meta_feed", "tiktok", "google_search", "snapchat"], store=store)
    cid = plan["campaign_id"]

    messy_csv = (
        "\ufeffAd Name,Platform,Impressions,Link Clicks,Amount Spent,Purchases,Purchase Conversion Value\n"
        'v-winner,meta_feed,"45,000","1,800","$1,200.00",120,"$7,200.00"\n'
        'v-fatigued,tiktok,"80,000",400,"$950.00",8,"$480.00"\n'
        'v-under,snapchat,"18,000",360,"$1,500.00",6,"$600.00"\n'
        'v-low-sample,meta_reels,180,6,"$18.00",2,"$240.00"\n'
        'v-search-roas,google_search,"6,000",105,"$300.00",20,"$1,800.00"\n'
    )

    result = optimize_csv_text(messy_csv, campaign_plan=plan, target_roas=3.0)
    store.save_optimization(cid, result)

    by_id = {m["variant_id"]: m for m in result["metrics"]}
    assert set(by_id.keys()) == {"v-winner", "v-fatigued", "v-under", "v-low-sample", "v-search-roas"}

    assert by_id["v-winner"]["classification"] == "winner"
    assert by_id["v-winner"]["action"] == "scale"

    assert by_id["v-fatigued"]["classification"] == "fatigued"
    assert by_id["v-fatigued"]["action"] in ("refresh", "pause")

    assert by_id["v-under"]["classification"] == "underperforming"
    assert by_id["v-under"]["action"] in ("pause", "refresh")

    assert by_id["v-low-sample"]["sample_sufficient"] is False
    assert by_id["v-low-sample"]["classification"] == "learning"
    assert by_id["v-low-sample"]["action"] == "gather_data"

    assert by_id["v-search-roas"]["roas"] == pytest.approx(6.0, rel=1e-2)
    assert by_id["v-search-roas"]["action"] != "pause"

    summary = result["summary"]
    assert summary["total_spend"] == pytest.approx(3968.0)
    assert summary["total_revenue"] == pytest.approx(10320.0)
    assert summary["blended_roas"] == pytest.approx(10320.0 / 3968.0, rel=1e-2)
    assert summary["blended_ctr"] > 0 and summary["blended_cpc"] > 0 and summary["blended_cpa"] > 0

    realloc = {r["variant_id"]: r for r in result["budget_reallocation"]}
    assert realloc["v-winner"]["budget_delta_percent"] > 0
    assert realloc["v-under"]["budget_delta_percent"] < 0

    round2 = result["round2_variants"]
    assert isinstance(round2, list) and len(round2) >= 1
    r2_models = []
    for item in round2:
        if isinstance(item, dict) and {"platform", "headline", "primary_text"}.issubset(item.keys()):
            cand = dict(item)
            cand.setdefault("variant_id", f"s10-r2-{len(r2_models) + 1}")
            cand.setdefault("cta", "Shop Now")
            cand.setdefault("utm_url", "https://example.com/espresso")
            r2_models.append(ad_variant_cls.model_validate(cand))
    if r2_models:
        r2_audit = audit_variants(r2_models, brand=brand)
        assert r2_audit.passed is True
        assert r2_audit.blockers_count == 0

    persisted = store.get_optimizations(cid)
    assert len(persisted) >= 1
