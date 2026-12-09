"""Unit and integration tests for the hardened FastMCP server."""
from __future__ import annotations

import json

import pytest

import mcp_server


def test_mcp_full_lifecycle_and_resources(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAND_MEMORY_DB", str(tmp_path / "mcp.db"))
    monkeypatch.setenv("OUTPUTS_DIR", str(tmp_path / "outputs"))
    monkeypatch.setenv("LLM_PROVIDER", "mock")

    # Brand CRUD
    saved = mcp_server.save_brand_profile(
        brand_name="Noor MCP",
        tone="warm",
        forbidden_words=["miracle"],
        primary_color="#0F172A",
    )
    assert saved["brand_name"] == "Noor MCP"
    assert mcp_server.get_brand_profile("Noor MCP")["tone"] == "warm"
    assert any(b["brand_name"] == "Noor MCP" for b in mcp_server.list_brands())

    # Campaign studio + CRUD + CSV export
    plan = mcp_server.generate_campaign(
        brand_name="Noor MCP",
        product_name="Vitamin C Serum",
        platforms=["meta_feed", "google_search", "x"],
    )
    cid = plan["campaign_id"]
    assert len(plan["variants"]) == 6
    assert mcp_server.get_campaign(cid)["campaign_id"] == cid
    assert any(c["id"] == cid for c in mcp_server.list_campaigns())

    csv_res = mcp_server.export_campaign_csv(cid, platform="x")
    assert "Post Copy" in csv_res["csv"]

    # Audit & revise
    bad = [{"variant_id": "v1", "platform": "google_search", "headline": "Miracle Cure!", "description": "100% effective", "cta": ""}]
    rep = mcp_server.audit_ad_copy(bad)
    assert rep["passed"] is False
    rev = mcp_server.revise_ad_copy(bad, product_name="Glow Serum")
    assert rev["critic"]["passed"] is True

    # Linked optimization (LFI-free)
    with pytest.raises(ValueError):
        mcp_server.optimize_campaign_metrics("/etc/passwd")
    opt = mcp_server.optimize_campaign_metrics(
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\n"
        "meta_feed-en-1,meta_feed,10000,300,100,20,600\n",
        campaign_id=cid,
    )
    assert opt["summary"]["winners"] == 1
    assert opt.get("optimization_id")

    # Legacy export_campaign_bundle shadowing bug regression
    bundle = mcp_server.export_campaign_bundle("سيروم فيتامين سي", description="سيروم للبشرة")
    assert bundle["markdown_path"].endswith(".md")
    assert bundle["json_path"].endswith(".json")

    # MCP resources
    brands_res = json.loads(mcp_server.resource_brands())
    campaigns_res = json.loads(mcp_server.resource_campaigns())
    assert any(b["brand_name"] == "Noor MCP" for b in brands_res)
    assert any(c["id"] == cid for c in campaigns_res)

    assert mcp_server.delete_campaign(cid)["deleted"] is True
    assert mcp_server.delete_brand_profile("Noor MCP")["deleted"] is True
