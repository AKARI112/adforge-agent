"""MCP stdio server exposing CommercePulse tools to Claude Code / MCP clients.

Uses the official ``mcp`` Python SDK (FastMCP). Run with:
    PYTHONPATH=src python -m mcp_server
"""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from agent.engine import CommercePulseAgent
from agents.critic import audit_variants
from agents.optimizer import optimize
from agents.orchestrator import run_campaign
from config import Settings
from generators.svg_renderer import render_svg_creatives as _render_svgs
from models.schemas import AdVariant, BrandKit, ProductBrief
from storage.db import CampaignStore
from tools.brand_memory import BrandMemory, BrandProfile
from tools.campaign_generator import generate_campaign as _legacy_campaign
from tools.export_bundle import export_bundle
from tools.product_analyzer import analyze_product

mcp = FastMCP("commercepulse")
_settings = Settings.from_env()
_memory = BrandMemory(_settings.db_path)
_store = CampaignStore(_settings.db_path)


@mcp.tool()
def save_brand_profile(
    brand_name: str,
    tone: str = "friendly and confident",
    target_audience: str = "online shoppers",
    forbidden_words: list[str] | None = None,
    visual_style: str = "clean, modern, high-contrast product photography",
) -> dict:
    """Save a brand profile (tone, audience, forbidden words, visual style)."""
    profile = _memory.save(
        BrandProfile(
            brand_name=brand_name,
            tone=tone,
            target_audience=target_audience,
            forbidden_words=forbidden_words or [],
            visual_style=visual_style,
        )
    )
    return profile.to_dict()


@mcp.tool()
def get_brand_profile(brand_name: str) -> dict:
    """Retrieve a saved brand profile by name."""
    profile = _memory.get(brand_name)
    return profile.to_dict() if profile else {"error": "Brand profile not found"}


@mcp.tool()
def analyze_product_tool(
    product_name: str, description: str = "", price: float | None = None
) -> dict:
    """Analyze a product: positioning, USP, pricing tiers, pain points."""
    return analyze_product(product_name, description=description, price=price)


@mcp.tool()
def generate_campaign_tool(
    product_name: str,
    description: str = "",
    brand_name: str | None = None,
    price: float | None = None,
) -> dict:
    """Generate bilingual AR/EN SEO copy, Meta/TikTok ads and video scripts."""
    brand = _memory.get(brand_name) if brand_name else None
    analysis = analyze_product(product_name, description=description, price=price)
    return _legacy_campaign(analysis, brand)


@mcp.tool()
def run_agent_tool(
    product_name: str,
    description: str = "",
    brand_name: str | None = None,
    price: float | None = None,
    export: bool = False,
) -> dict:
    """Run the full agent loop (Plan -> Tools -> Self-Critique -> Final)."""
    agent = CommercePulseAgent(settings=_settings, brand_memory=_memory)
    return agent.run(
        product_name=product_name,
        description=description,
        brand_name=brand_name,
        price=price,
        export=export,
    )


@mcp.tool()
def export_campaign_bundle(product_name: str, description: str = "") -> dict:
    """Generate a campaign and export it as Markdown + JSON in outputs/."""
    analysis = analyze_product(product_name, description=description)
    campaign = generate_campaign(analysis)
    return export_bundle(
        {"analysis": analysis, "campaign": campaign}, _settings.outputs_path
    )


@mcp.tool()
def generate_campaign(brand_name: str = "(اسم متجرك) | (Your Store Name)",
                      product_name: str = "(اسم منتجك) | (Your Product Name)",
                      budget: float = 1500.0, language: str = "bilingual",
                      platforms: list[str] | None = None) -> dict:
    """Multi-agent campaign: Strategist -> Creative -> Critic -> revise."""
    lang = language if language in ("en", "ar", "bilingual") else "bilingual"
    return run_campaign(BrandKit(brand_name=brand_name, languages=lang),
                        ProductBrief(product_name=product_name, monthly_budget=budget),
                        platforms=platforms, store=_store)


@mcp.tool()
def audit_ad_copy(variants: list[dict], forbidden_claims: list[str] | None = None) -> dict:
    """Policy/character-limit audit of ad variants; returns CriticReport."""
    brand = BrandKit(forbidden_claims=forbidden_claims or [])
    parsed = [AdVariant(**v) for v in variants]
    return audit_variants(parsed, brand).model_dump()


@mcp.tool()
def render_svg_creatives(headline: str,
                              brand_name: str = "(اسم متجرك) | (Your Store Name)",
                              offer: str = "", cta: str = "Shop Now") -> dict:
    """Render SVG ad banners in square/story/landscape (AR RTL supported)."""
    return _render_svgs(headline, brand_name=brand_name, offer=offer, cta=cta)




@mcp.tool()
def optimize_campaign_metrics(metrics_csv: str) -> dict:
    """Optimize from performance CSV text: CTR/CPC/CPA/ROAS + Round 2."""
    return optimize(metrics_csv)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
