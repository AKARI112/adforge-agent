import asyncio
import io
import json
import xml.etree.ElementTree as ET
import zipfile

import pytest
from fastapi.testclient import TestClient

from agents.critic import audit_variants
from agents.optimizer import optimize
from agents.orchestrator import run_campaign
from generators.exporter import export_zip_bytes, google_ads_csv, meta_ads_csv
from generators.svg_renderer import render_svg, render_svg_creatives
from generators.utm_builder import build_utm_url
from models.schemas import AdVariant, BrandKit, ProductBrief
from storage.db import CampaignStore
from web.app import create_app


def test_brandkit_hex_validation():
    with pytest.raises(Exception):
        BrandKit(primary_color="red")
    assert BrandKit(primary_color="#aabbcc").primary_color == "#AABBCC"


def test_orchestrator_bilingual_and_trace(tmp_path):
    store = CampaignStore(tmp_path / "t.db")
    plan = run_campaign(BrandKit(), ProductBrief(), store=store)
    assert len(plan["variants"]) == 10
    assert {v["language"] for v in plan["variants"]} == {"en", "ar"}
    assert plan["critic"]["score"] >= 85
    assert sum(s["percent"] for s in plan["funnel_budget_split"].values()) == 100
    assert plan["funnel_budget_split"]["BOF"]["percent"] > plan["funnel_budget_split"]["TOF"]["percent"]
    assert store.get_campaign(plan["campaign_id"])["campaign_id"] == plan["campaign_id"]


def test_critic_auto_revision_improves_bad_ad():
    bad = [AdVariant(variant_id="g1", platform="google_search",
                     headline="x" * 60, description="guaranteed results " + "y" * 120,
                     hook="miracle cure", primary_text="100% effective", cta="")]
    before = audit_variants(bad, BrandKit())
    assert before.score < 85 and before.char_limit_violations and before.policy_flags
    plan = run_campaign(BrandKit(), ProductBrief(), initial_variants=bad)
    assert plan["revisions"] >= 1
    assert plan["critic"]["score"] > before.score
    v = plan["variants"][0]
    assert len(v["headline"]) <= 30 and len(v["description"]) <= 90


def test_svg_valid_xml_en_ar_all_ratios():
    for size in ("square", "story", "landscape"):
        ET.fromstring(render_svg("Hello <World> & Co", size=size))
        ar = render_svg("اكتشف منتجك الآن", brand_name="(اسم متجرك)", size=size)
        ET.fromstring(ar)
        assert 'dir="rtl"' in ar
    assert set(render_svg_creatives("Hi")) == {"square", "story", "landscape"}


def test_utm_builder():
    url = build_utm_url("https://example.com/p?x=1", "Meta Feed",
                        campaign="My Campaign!", content="ad 1")
    assert "utm_source=meta-feed" in url and "utm_campaign=my-campaign" in url
    assert "utm_content=ad-1" in url and "x=1" in url


def test_exporter_csv_zip():
    plan = run_campaign(BrandKit(), ProductBrief())
    assert "Campaign Name" in meta_ads_csv(plan)
    assert "Headline 1" in google_ads_csv(plan)
    names = zipfile.ZipFile(io.BytesIO(export_zip_bytes(plan))).namelist()
    for expected in ("playbook.md", "campaign.json", "meta_ads.csv",
                     "google_ads.csv", "prompt_pack.md", "creatives/square.svg",
                     "creatives/story.svg", "creatives/landscape.svg"):
        assert expected in names


def test_optimizer_math_and_classification():
    result = optimize("variant_id,platform,impressions,clicks,spend,conversions,revenue\n"
                      "a,meta_feed,10000,300,100,20,600\n"
                      "b,tiktok,20000,100,100,2,50\n")
    a, b = result["metrics"]
    assert a["ctr"] == 0.03 and a["cpc"] == round(100 / 300, 4)
    assert a["cpa"] == 5.0 and a["roas"] == 6.0
    assert a["classification"] == "winner" and b["classification"] == "fatigued"
    assert result["round2_variants"]


def test_web_studio_and_downloads(tmp_path):
    client = TestClient(create_app(db_path=tmp_path / "w.db",
                                   output_dir=tmp_path / "out"))
    assert client.get("/health").json()["status"] == "ok"
    r = client.post("/api/campaigns/create", json={"budget": 900})
    assert r.status_code == 200
    plan = r.json()
    assert plan["svgs"]["square"].startswith("<svg")
    cid = plan["campaign_id"]
    z = client.get(f"/api/campaigns/{cid}/export.zip")
    assert z.status_code == 200 and z.content[:2] == b"PK"
    assert "Campaign Name" in client.get(f"/api/campaigns/{cid}/meta.csv").text
    assert "Headline 1" in client.get(f"/api/campaigns/{cid}/google.csv").text
    up = client.post("/api/optimize", files={
        "file": ("m.csv", "variant_id,platform,impressions,clicks,spend,"
                          "conversions,revenue\na,meta,1000,50,10,5,100\n", "text/csv")})
    assert up.status_code == 200 and up.json()["summary"]["variants"] == 1


def test_mcp_tools_and_async_llm(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAND_MEMORY_DB", str(tmp_path / "m.db"))
    import mcp_server

    plan = mcp_server.generate_campaign()
    assert plan["variants"]
    report = mcp_server.audit_ad_copy([{
        "variant_id": "x", "platform": "google_search", "headline": "z" * 40}])
    assert report["char_limit_violations"]
    assert "<svg" in mcp_server.render_svg_creatives("مرحبا")["square"]
    opt = mcp_server.optimize_campaign_metrics(
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\n"
        "a,meta,1000,50,10,5,100\n")
    assert opt["metrics"][0]["roas"] == 10.0
    from agent.llm import get_llm_provider
    from config import Settings
    text = asyncio.run(get_llm_provider(Settings()).complete_async("hi"))
    assert "mock" in text


def test_examples_are_placeholders():
    kit = json.load(open("examples/brand_kit_bilingual.json", encoding="utf-8"))
    assert "(اسم متجرك)" in kit["brand_name"]
    brief = json.load(open("examples/product_brief.json", encoding="utf-8"))
    assert "(اسم منتجك)" in brief["product_name"]
