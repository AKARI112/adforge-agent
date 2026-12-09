"""export_bundle tool: write campaign assets as Markdown + JSON bundles."""
from __future__ import annotations

import json
import re
from pathlib import Path


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "campaign"


def render_markdown(bundle: dict) -> str:
    campaign = bundle.get("campaign", bundle)
    analysis = bundle.get("analysis", {})
    seo = campaign.get("seo", {})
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
    for ad in campaign.get("ads", []):
        lines += [
            f"### {ad['platform'].title()} — {ad['hook_en']}",
            f"- EN: {ad['primary_text_en']} [{ad['cta_en']}]",
            f"- AR: {ad['primary_text_ar']} [{ad['cta_ar']}]",
            "",
        ]
    lines.append("## Video Scripts")
    for video in campaign.get("video_scripts", []):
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
            lines.append(f"- {tier['tier']}: ${tier['price']:.2f} — {tier['includes']}")
        lines.append("")
    return "\n".join(lines)


def export_bundle(bundle: dict, output_dir: str | Path = "outputs") -> dict:
    """Write ``<slug>.md`` and ``<slug>.json`` into ``output_dir``."""
    campaign = bundle.get("campaign", bundle)
    slug = _slugify(campaign.get("product_name", "campaign"))
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / f"{slug}.md"
    json_path = out / f"{slug}.json"
    md_path.write_text(render_markdown(bundle), encoding="utf-8")
    json_path.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"markdown_path": str(md_path), "json_path": str(json_path), "slug": slug}
