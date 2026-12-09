"""Campaign bundle exporter: bulk CSVs, playbook, prompt pack, ZIP."""
from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

from generators.svg_renderer import render_svg_creatives


def meta_ads_csv(plan: dict) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Campaign Name", "Ad Set Name", "Ad Name", "Primary Text",
                     "Headline", "Call to Action", "Website URL"])
    for v in plan.get("variants", []):
        if v["platform"].startswith("meta") or v["platform"] in ("tiktok", "snapchat"):
            writer.writerow([plan["product"]["product_name"], v["platform"],
                             v["variant_id"], v["primary_text"], v["headline"],
                             v["cta"], v["utm_url"]])
    return out.getvalue()


def google_ads_csv(plan: dict) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Campaign", "Ad Group", "Headline 1", "Description 1", "Final URL"])
    for v in plan.get("variants", []):
        if v["platform"] == "google_search":
            writer.writerow([plan["product"]["product_name"], v["angle"],
                             v["headline"][:30], v["description"][:90], v["utm_url"]])
    return out.getvalue()


def prompt_pack(plan: dict) -> str:
    lines = ["# AI Image & Video Prompt Pack", ""]
    for v in plan.get("variants", []):
        mp = v.get("media_prompt") or {}
        lines += [f"## {v['variant_id']} ({v['platform']}, {v['language']})",
                  f"- Image: {(mp.get('image_prompt') or {}).get('prompt', '')}",
                  f"- Video: {(mp.get('video_prompt') or {}).get('prompt', '')}",
                  "- Storyboard: " + " → ".join(v.get("video_storyboard_beats", [])), ""]
    return "\n".join(lines)


def playbook_markdown(plan: dict) -> str:
    brand, product = plan["brand"], plan["product"]
    lines = [f"# Campaign Playbook — {product['product_name']}",
             f"Brand: {brand['brand_name']} | Objective: {product['objective']} | "
             f"Budget: {product['monthly_budget']}",
             f"Critic score: {plan['critic']['score']}/100 "
             f"(revisions: {plan.get('revisions', 0)})", "",
             "## Funnel Budget Split"]
    for stage, data in (plan.get("funnel_budget_split") or {}).items():
        lines.append(f"- {stage}: {data['percent']}% ({data['amount']})")
    lines += ["", "## Angles"]
    for a in plan.get("angles", []):
        lines.append(f"- **{a['angle']}**: {a['message_en']} / {a['message_ar']}")
    lines += ["", "## Ad Variants"]
    for v in plan.get("variants", []):
        lines += [f"### {v['variant_id']} ({v['platform']}, {v['language']}, {v['angle']})",
                  f"- Hook: {v['hook']}", f"- Headline: {v['headline']}",
                  f"- Primary text: {v['primary_text']}", f"- CTA: {v['cta']}",
                  f"- URL: {v['utm_url']}", ""]
    lines += ["## A/B Hypotheses"]
    for h in plan.get("ab_hypotheses", []):
        lines.append(f"- {h['test']}: {h['a']} vs {h['b']} (metric: {h['metric']})")
    return "\n".join(lines) + "\n"


def campaign_svgs(plan: dict) -> dict[str, str]:
    brand, product = plan["brand"], plan["product"]
    headline = product["product_name"]
    return render_svg_creatives(
        headline, brand_name=brand["brand_name"],
        cta="Shop Now", offer=product.get("offer") or "",
        primary_color=brand["primary_color"], secondary_color=brand["secondary_color"],
        accent_color=brand["accent_color"], subtext=brand.get("tone", ""))


def export_zip_bytes(plan: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("playbook.md", playbook_markdown(plan))
        zf.writestr("campaign.json", json.dumps(plan, ensure_ascii=False, indent=2))
        zf.writestr("meta_ads.csv", meta_ads_csv(plan))
        zf.writestr("google_ads.csv", google_ads_csv(plan))
        zf.writestr("prompt_pack.md", prompt_pack(plan))
        for name, svg in campaign_svgs(plan).items():
            zf.writestr(f"creatives/{name}.svg", svg)
    return buffer.getvalue()


def export_bundle_zip(plan: dict, out_dir: str | Path) -> str:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"campaign-{plan.get('campaign_id', 'export')}.zip"
    path.write_bytes(export_zip_bytes(plan))
    return str(path)
