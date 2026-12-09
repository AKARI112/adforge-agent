"""Hardened MCP stdio server exposing AdForge Studio tools & resources to MCP clients.

Uses lazy Settings/Store/Memory initialization (zero import-time DB creation),
LFI-free CSV optimization, full Brand/Campaign CRUD, and MCP resources.
Run with:
    PYTHONPATH=src python -m mcp_server
"""
from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import FastMCP

from agent.engine import AdForgeAgent
from agents.critic import audit_variants, revise_variants
from agents.optimizer import optimize_csv_text
from agents.orchestrator import run_campaign
from config import Settings
from generators.exporter import (
    google_ads_csv,
    meta_ads_csv,
    snapchat_ads_csv,
    tiktok_ads_csv,
    x_ads_csv,
)
from generators.svg_renderer import render_svg_creatives as _render_svgs
from models.schemas import AdVariant, BrandKit, ProductBrief
from storage.db import CampaignStore
from tools.brand_memory import BrandMemory, BrandProfile
from tools.campaign_generator import generate_campaign as _legacy_campaign
from tools.export_bundle import export_bundle
from tools.product_analyzer import analyze_product

mcp = FastMCP("adforge")


def _get_settings() -> Settings:
    return Settings.from_env()


def _get_store() -> CampaignStore:
    return CampaignStore(_get_settings().db_path)


def _get_memory() -> BrandMemory:
    return BrandMemory(_get_settings().db_path)


# -- Brand tools ----------------------------------------------------------
@mcp.tool()
def save_brand_profile(
    brand_name: str,
    tone: str = "friendly and confident",
    target_audience: str = "online shoppers",
    forbidden_words: list[str] | None = None,
    visual_style: str = "clean, modern, high-contrast product photography",
    languages: str = "bilingual",
    language: str | None = None,
    primary_color: str = "#111827",
    secondary_color: str = "#F59E0B",
    accent_color: str = "#2563EB",
    website_url: str = "",
) -> dict[str, Any]:
    """Save or update a brand profile / kit in the unified SQLite store."""
    resolved_lang = (language or languages or "bilingual").strip().lower()
    kit = BrandKit(
        brand_name=brand_name,
        tone=tone,
        target_audience=target_audience,
        forbidden_claims=list(forbidden_words or []),
        visual_style=visual_style,
        languages=resolved_lang if resolved_lang in ("en", "ar", "bilingual") else "bilingual",  # type: ignore[arg-type]
        primary_color=primary_color,
        secondary_color=secondary_color,
        accent_color=accent_color,
        website_url=website_url,
    )
    store = _get_store()
    brand_id = store.save_brand(kit.model_dump())
    saved = store.get_brand(brand_id) or kit.model_dump()
    saved.setdefault("forbidden_words", list(saved.get("forbidden_claims") or []))
    saved.setdefault("language", saved.get("languages", "bilingual"))
    return saved


@mcp.tool()
def get_brand_profile(brand_name: str) -> dict[str, Any]:
    """Retrieve a saved brand profile by name or ID."""
    found = _get_store().get_brand(brand_name)
    if not found:
        return {"error": "Brand profile not found"}
    found.setdefault("forbidden_words", list(found.get("forbidden_claims") or []))
    found.setdefault("language", found.get("languages", "bilingual"))
    return found


@mcp.tool()
def list_brands() -> list[dict[str, Any]]:
    """List all saved brand profiles / kits."""
    return _get_store().list_brands()


@mcp.tool()
def delete_brand_profile(brand_name: str) -> dict[str, Any]:
    """Delete a saved brand profile by name or ID."""
    deleted = _get_store().delete_brand(brand_name)
    return {"deleted": deleted, "brand": brand_name}


@mcp.tool()
def delete_brand(brand_name: str) -> dict[str, Any]:
    """Delete a saved brand kit by name or ID."""
    deleted = _get_store().delete_brand(brand_name)
    return {"deleted": deleted, "brand": brand_name}


# -- Legacy tools (fixed & preserved for backward compatibility) ----------
@mcp.tool()
def analyze_product_tool(
    product_name: str,
    description: str = "",
    price: float | None = None,
    currency: str = "USD",
) -> dict[str, Any]:
    """Analyze a product: positioning, USP, pricing tiers, EN/AR pain points."""
    return analyze_product(product_name, description=description, price=price, currency=currency)


@mcp.tool()
def generate_campaign_tool(
    product_name: str,
    description: str = "",
    brand_name: str | None = None,
    price: float | None = None,
    currency: str = "USD",
) -> dict[str, Any]:
    """Generate bilingual AR/EN SEO copy, Meta/TikTok ads and video scripts."""
    brand = _get_memory().get(brand_name) if brand_name else None
    analysis = analyze_product(product_name, description=description, price=price, currency=currency)
    return _legacy_campaign(analysis, brand)


@mcp.tool()
def run_agent_tool(
    product_name: str,
    description: str = "",
    brand_name: str | None = None,
    price: float | None = None,
    currency: str = "USD",
    export: bool = False,
) -> dict[str, Any]:
    """Run the legacy tool-calling agent loop (Plan -> Tools -> Self-Critique -> Final)."""
    settings = _get_settings()
    agent = AdForgeAgent(settings=settings, brand_memory=BrandMemory(settings.db_path))
    return agent.run(
        product_name=product_name,
        description=description,
        brand_name=brand_name,
        price=price,
        currency=currency,
        export=export,
    )


@mcp.tool()
def export_campaign_bundle(
    product_name: str,
    description: str = "",
    brand_name: str | None = None,
    price: float | None = None,
    currency: str = "USD",
) -> dict[str, str]:
    """Generate a legacy bilingual campaign and export it as Markdown + JSON in outputs/."""
    settings = _get_settings()
    brand: BrandProfile | None = _get_memory().get(brand_name) if brand_name else None
    analysis = analyze_product(product_name, description=description, price=price, currency=currency)
    campaign = _legacy_campaign(analysis, brand)
    return export_bundle({"analysis": analysis, "campaign": campaign}, settings.outputs_path)


# -- Multi-Agent Studio tools ---------------------------------------------
@mcp.tool()
def generate_campaign(
    brand_name: str = "(اسم متجرك) | (Your Store Name)",
    product_name: str = "(اسم منتجك) | (Your Product Name)",
    budget: float = 1500.0,
    language: str = "bilingual",
    platforms: list[str] | None = None,
    objective: str = "conversions",
    offer: str = "",
    price: float | None = None,
    currency: str = "USD",
    landing_page_url: str = "https://example.com/product",
    variants_per_platform: int = 1,
) -> dict[str, Any]:
    """Multi-agent campaign studio: Strategist -> Creative -> Critic -> Auto-Revise."""
    settings = _get_settings()
    store = CampaignStore(settings.db_path)
    saved_brand = store.get_brand(brand_name)
    lang = language if language in ("en", "ar", "bilingual") else "bilingual"
    if saved_brand:
        brand_kit = BrandKit.from_template_dict(saved_brand).model_copy(update={"languages": lang})
    else:
        brand_kit = BrandKit(brand_name=brand_name, languages=lang)  # type: ignore[arg-type]

    obj = objective if objective in ("awareness", "traffic", "conversions") else "conversions"
    product = ProductBrief(
        product_name=product_name,
        monthly_budget=budget,
        offer=offer,
        price=price,
        currency=currency,
        objective=obj,  # type: ignore[arg-type]
        landing_page_url=landing_page_url,
    )
    return run_campaign(
        brand_kit,
        product,
        platforms=platforms,
        store=store,
        settings=settings,
        variants_per_platform=variants_per_platform,
    )


@mcp.tool()
def list_campaigns(
    limit: int = 20,
    offset: int = 0,
    brand_name: str | None = None,
    q: str | None = None,
) -> list[dict[str, Any]]:
    """List saved campaigns with pagination and optional brand/text search."""
    return _get_store().list_campaigns(limit=limit, offset=offset, brand_name=brand_name, q=q)


@mcp.tool()
def get_campaign(campaign_id: str) -> dict[str, Any]:
    """Retrieve a saved campaign plan by ID."""
    plan = _get_store().get_campaign(campaign_id)
    return plan if plan is not None else {"error": "Campaign not found"}


@mcp.tool()
def delete_campaign(campaign_id: str) -> dict[str, Any]:
    """Delete a saved campaign and its cascaded variants/audits."""
    deleted = _get_store().delete_campaign(campaign_id)
    return {"deleted": deleted, "campaign_id": campaign_id}


@mcp.tool()
def audit_ad_copy(
    variants: list[dict[str, Any]],
    forbidden_claims: list[str] | None = None,
    threshold: int = 85,
) -> dict[str, Any]:
    """Policy, Arabic-normalized, and character-limit audit of ad variants."""
    brand = BrandKit(forbidden_claims=forbidden_claims or [])
    parsed = [AdVariant(**v) for v in variants]
    return audit_variants(parsed, brand, threshold=threshold).model_dump()


@mcp.tool()
def revise_ad_copy(
    variants: list[dict[str, Any]],
    forbidden_claims: list[str] | None = None,
    product_name: str = "",
    brand_name: str = "",
) -> dict[str, Any]:
    """Auto-revise ad variants to remove prohibited claims and satisfy platform limits."""
    brand = BrandKit(
        brand_name=brand_name or "(اسم متجرك) | (Your Store Name)",
        forbidden_claims=forbidden_claims or [],
    )
    product = ProductBrief(product_name=product_name or "(اسم منتجك) | (Your Product Name)")
    parsed = [AdVariant(**v) for v in variants]
    before = audit_variants(parsed, brand)
    revised = revise_variants(parsed, brand, report=before, product=product)
    after = audit_variants(revised, brand)
    return {
        "variants": [v.model_dump() for v in revised],
        "critic": after.model_dump(),
    }


@mcp.tool()
def render_svg_creatives(
    headline: str,
    brand_name: str = "(اسم متجرك) | (Your Store Name)",
    offer: str = "",
    cta: str = "Shop Now",
    primary_color: str = "#0F172A",
    secondary_color: str = "#F59E0B",
    accent_color: str = "#38BDF8",
    template: str = "bold_gradient",
    show_safe_zone: bool = False,
) -> dict[str, str]:
    """Render secure SVG ad banners in square/story/landscape (AR RTL supported)."""
    return _render_svgs(
        headline,
        brand_name=brand_name,
        offer=offer,
        cta=cta,
        primary_color=primary_color,
        secondary_color=secondary_color,
        accent_color=accent_color,
        template=template,
        show_safe_zone=show_safe_zone,
    )


@mcp.tool()
def export_campaign_csv(campaign_id: str, platform: str = "meta") -> dict[str, Any]:
    """Export a saved campaign's formula-safe CSV for meta, google, tiktok, snapchat, or x."""
    plan = _get_store().get_campaign(campaign_id)
    if plan is None:
        return {"error": "Campaign not found"}
    exporters = {
        "meta": meta_ads_csv,
        "google": google_ads_csv,
        "tiktok": tiktok_ads_csv,
        "snapchat": snapchat_ads_csv,
        "x": x_ads_csv,
    }
    key = platform.strip().lower()
    if key not in exporters:
        return {"error": f"Unsupported platform: {platform!r}. Allowed: {list(exporters)}"}
    return {"campaign_id": campaign_id, "platform": key, "csv": exporters[key](plan)}


@mcp.tool()
def optimize_campaign_metrics(
    metrics_csv: str,
    campaign_id: str = "",
    target_roas: float = 3.0,
) -> dict[str, Any]:
    """Optimize strictly from raw performance CSV text (LFI-free), optionally persisting to campaign_id."""
    store = _get_store()
    plan: dict[str, Any] | None = None
    linked = (campaign_id or "").strip()
    if linked:
        plan = store.get_campaign(linked)
        if plan is None:
            return {"error": f"Campaign not found: {linked}"}
    result = optimize_csv_text(metrics_csv, campaign_plan=plan, target_roas=target_roas)
    if linked:
        opt_id = store.save_optimization(linked, result)
        result["optimization_id"] = opt_id
    return result


# -- MCP Resources --------------------------------------------------------
@mcp.resource("adforge://brands")
def resource_brands() -> str:
    """List of all saved brand kits as JSON."""
    return json.dumps(_get_store().list_brands(), ensure_ascii=False, indent=2)


@mcp.resource("adforge://campaigns")
def resource_campaigns() -> str:
    """List of recent saved campaigns as JSON."""
    return json.dumps(_get_store().list_campaigns(limit=50), ensure_ascii=False, indent=2)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
