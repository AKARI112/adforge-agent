"""export_bundle tool: write campaign assets as Arabic-safe Markdown + JSON bundles."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from generators.utm_builder import slugify


def _slugify(text: str) -> str:
    return slugify(text)


def _format_tier_price(price: float, currency: str) -> str:
    curr = (currency or "USD").strip().upper()
    symbols = {"USD": "$", "EUR": "€", "GBP": "£"}
    if curr in symbols:
        return f"{symbols[curr]}{price:.2f}"
    return f"{price:.2f} {curr}"


def render_markdown(bundle: dict[str, Any]) -> str:
    campaign = bundle.get("campaign", bundle)
    analysis = bundle.get("analysis", {})
    seo = campaign.get("seo", {})
    currency = analysis.get("currency") or campaign.get("currency") or "USD"
    lines = [
        f"# {campaign.get('product_name', 'Campaign')} — {campaign.get('brand_name', '')}",
        "",
        "## Positioning",
        analysis.get("positioning", ""),
        "",
        "## SEO Description (English)",
        seo.get("description_en", ""),
        "",
        "## وصف المنتج (العربية)",
        seo.get("description_ar", ""),
        "",
        "## Ads",
    ]
    ads_raw = campaign.get("ads", [])
    ads_list = ads_raw if isinstance(ads_raw, list) else []
    for ad in ads_list:
        lines += [
            f"### {ad['platform'].title()} — {ad['hook_en']}",
            f"- EN: {ad['primary_text_en']} [{ad['cta_en']}]",
            f"- AR: {ad['primary_text_ar']} [{ad['cta_ar']}]",
            "",
        ]
    lines.append("## Video Scripts")
    videos_raw = campaign.get("video_scripts", [])
    videos_list = videos_raw if isinstance(videos_raw, list) else []
    for video in videos_list:
        lines += [
            f"### {video['format']}",
            f"- Hook EN: {video['hook_en']}",
            f"- Hook AR: {video['hook_ar']}",
            f"- Script EN: {video['script_en']}",
            f"- Script AR: {video['script_ar']}",
            "",
        ]
    if analysis.get("pricing_tiers"):
        lines.append("## Pricing Tiers")
        for tier in analysis["pricing_tiers"]:
            tier_curr = tier.get("currency") or currency
            lines.append(
                f"- {tier['tier']}: {_format_tier_price(float(tier['price']), tier_curr)} — {tier['includes']}"
            )
        lines.append("")
    return "\n".join(lines)


def export_bundle(
    bundle: dict[str, Any] | None = None,
    output_dir: str | Path = "outputs",
    *,
    product_name: str | None = None,
    analysis: dict[str, Any] | None = None,
    campaign: dict[str, Any] | None = None,
    critique: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Write ``<slug>.md`` and ``<slug>.json`` safely into ``output_dir``."""
    if bundle is None:
        camp_dict = dict(campaign or {})
        if product_name and not camp_dict.get("product_name"):
            camp_dict["product_name"] = product_name
        bundle = {
            "product_name": product_name or camp_dict.get("product_name", "campaign"),
            "analysis": dict(analysis or {}),
            "campaign": camp_dict,
            "critique": dict(critique or {}),
        }
    camp = bundle.get("campaign", bundle)
    resolved_name = (
        product_name
        or (camp.get("product_name") if isinstance(camp, dict) else None)
        or (bundle.get("analysis", {}).get("product_name") if isinstance(bundle.get("analysis"), dict) else None)
        or bundle.get("product_name")
        or "campaign"
    )
    slug = _slugify(str(resolved_name))
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    md_path = (out / f"{slug}.md").resolve()
    json_path = (out / f"{slug}.json").resolve()
    if md_path.parent != out or json_path.parent != out:
        raise ValueError("Unsafe export path detected")
    md_path.write_text(render_markdown(bundle), encoding="utf-8")
    json_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"markdown_path": str(md_path), "json_path": str(json_path), "slug": slug}
