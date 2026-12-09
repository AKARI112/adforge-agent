"""Hardened campaign bundle exporter: formula-safe platform CSVs, bilingual playbook, HTML preview, and SHA-256 manifest ZIP."""
from __future__ import annotations

import base64
import csv
import hashlib
import html
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from generators.svg_renderer import render_svg_creatives

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_EMBEDDED_FORMULA_RE = re.compile(r"(?:^|\s)(?:[=@]\w|\+\d|\+[A-Za-z]+\()")
_VALID_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _csv_safe(value: Any) -> str:
    """Neutralize Excel / Google Sheets CSV formula injection (leading or embedded tokens)."""
    text = "" if value is None else str(value)
    stripped = text.lstrip(" \t\r\n")
    if text and (
        text[0] in _CSV_FORMULA_PREFIXES
        or (stripped and stripped[0] in ("=", "+", "-", "@"))
        or _EMBEDDED_FORMULA_RE.search(text)
    ):
        return "'" + text
    return text


def _write_csv(headers: list[str], rows: list[list[Any]]) -> str:
    """Serialize rows as UTF-8 BOM Excel-friendly, formula-safe CSV."""
    out = io.StringIO()
    out.write("\ufeff")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([_csv_safe(h) for h in headers])
    for row in rows:
        writer.writerow([_csv_safe(cell) for cell in row])
    return out.getvalue()


def sanitize_campaign_id(campaign_id: str) -> str:
    """Strictly validate campaign_id to prevent path traversal, CRLF, or quote injection."""
    if not isinstance(campaign_id, str):
        raise ValueError(f"Invalid campaign_id: {campaign_id!r}")
    raw = campaign_id.strip()
    if (
        not raw
        or raw != campaign_id
        or len(raw) > 64
        or ".." in raw
        or not _VALID_ID_RE.match(raw)
    ):
        raise ValueError(
            f"Unsafe or invalid campaign_id {campaign_id!r}: must match ^[A-Za-z0-9_-]{{1,64}}$"
        )
    return raw


def meta_ads_csv(plan: dict[str, Any]) -> str:
    headers = [
        "Campaign Name",
        "Ad Set Name",
        "Ad Name",
        "Language",
        "Angle",
        "Hook",
        "Primary Text",
        "Headline",
        "Description",
        "Call to Action",
        "Website URL",
    ]
    product_name = (plan.get("product") or {}).get("product_name", "Campaign")
    rows: list[list[Any]] = []
    for v in plan.get("variants") or []:
        if str(v.get("platform", "")).startswith("meta"):
            rows.append(
                [
                    product_name,
                    f"{v.get('platform', '')}-{v.get('funnel_stage', 'TOF')}",
                    v.get("variant_id", ""),
                    v.get("language", ""),
                    v.get("angle", ""),
                    v.get("hook", ""),
                    v.get("primary_text", ""),
                    v.get("headline", ""),
                    v.get("description", ""),
                    v.get("cta", ""),
                    v.get("utm_url", ""),
                ]
            )
    return _write_csv(headers, rows)


def google_ads_csv(plan: dict[str, Any]) -> str:
    headers = [
        "Campaign",
        "Ad Group",
        "Language",
        "Headline 1",
        "Headline 2",
        "Headline 3",
        "Description 1",
        "Description 2",
        "Path 1",
        "Path 2",
        "Keywords",
        "Final URL",
    ]
    product_name = (plan.get("product") or {}).get("product_name", "Campaign")
    rows: list[list[Any]] = []
    for v in plan.get("variants") or []:
        if v.get("platform") == "google_search":
            hls = list(v.get("headlines") or [])
            if not hls and v.get("headline"):
                hls = [v["headline"]]
            descs = list(v.get("descriptions") or [])
            if not descs and v.get("description"):
                descs = [v["description"]]
            paths = list(v.get("display_paths") or [])
            keywords = "; ".join(v.get("keywords") or [])
            rows.append(
                [
                    product_name,
                    v.get("angle", "search"),
                    v.get("language", ""),
                    (hls[0] if len(hls) > 0 else v.get("headline", ""))[:30],
                    (hls[1] if len(hls) > 1 else "")[:30],
                    (hls[2] if len(hls) > 2 else "")[:30],
                    (descs[0] if len(descs) > 0 else v.get("description", ""))[:90],
                    (descs[1] if len(descs) > 1 else "")[:90],
                    (paths[0] if len(paths) > 0 else "")[:15],
                    (paths[1] if len(paths) > 1 else "")[:15],
                    keywords,
                    v.get("utm_url", ""),
                ]
            )
    return _write_csv(headers, rows)


def tiktok_ads_csv(plan: dict[str, Any]) -> str:
    headers = [
        "Campaign Name",
        "Ad Group",
        "Ad Name",
        "Language",
        "Hook",
        "Ad Text",
        "Headline",
        "Hashtags",
        "Call to Action",
        "Landing Page URL",
    ]
    product_name = (plan.get("product") or {}).get("product_name", "Campaign")
    rows: list[list[Any]] = []
    for v in plan.get("variants") or []:
        if v.get("platform") == "tiktok":
            rows.append(
                [
                    product_name,
                    v.get("funnel_stage", "TOF"),
                    v.get("variant_id", ""),
                    v.get("language", ""),
                    v.get("hook", ""),
                    v.get("primary_text", ""),
                    v.get("headline", ""),
                    " ".join(v.get("hashtags") or []),
                    v.get("cta", ""),
                    v.get("utm_url", ""),
                ]
            )
    return _write_csv(headers, rows)


def snapchat_ads_csv(plan: dict[str, Any]) -> str:
    headers = [
        "Campaign Name",
        "Ad Squad",
        "Ad Name",
        "Language",
        "Brand Name",
        "Headline",
        "Primary Text",
        "Call to Action",
        "Attachment URL",
    ]
    product_name = (plan.get("product") or {}).get("product_name", "Campaign")
    brand_name = (plan.get("brand") or {}).get("brand_name", "")
    rows: list[list[Any]] = []
    for v in plan.get("variants") or []:
        if v.get("platform") == "snapchat":
            rows.append(
                [
                    product_name,
                    v.get("funnel_stage", "TOF"),
                    v.get("variant_id", ""),
                    v.get("language", ""),
                    brand_name,
                    v.get("headline", ""),
                    v.get("primary_text", ""),
                    v.get("cta", ""),
                    v.get("utm_url", ""),
                ]
            )
    return _write_csv(headers, rows)


def x_ads_csv(plan: dict[str, Any]) -> str:
    headers = [
        "Campaign Name",
        "Ad Group",
        "Tweet Name",
        "Language",
        "Post Copy",
        "Card Headline",
        "Hashtags",
        "Call to Action",
        "Website URL",
    ]
    product_name = (plan.get("product") or {}).get("product_name", "Campaign")
    rows: list[list[Any]] = []
    for v in plan.get("variants") or []:
        if v.get("platform") == "x":
            rows.append(
                [
                    product_name,
                    v.get("funnel_stage", "TOF"),
                    v.get("variant_id", ""),
                    v.get("language", ""),
                    v.get("primary_text", ""),
                    v.get("headline", ""),
                    " ".join(v.get("hashtags") or []),
                    v.get("cta", ""),
                    v.get("utm_url", ""),
                ]
            )
    return _write_csv(headers, rows)


def prompt_pack(plan: dict[str, Any]) -> str:
    lines = ["# AI Image & Video Prompt Pack", ""]
    for v in plan.get("variants") or []:
        mp = v.get("media_prompt") or {}
        img_prompt = (mp.get("image_prompt") or {}).get("prompt", "")
        vid_obj = mp.get("video_prompt")
        vid_prompt = (vid_obj or {}).get("prompt", "") if isinstance(vid_obj, dict) else ""
        beats = v.get("video_storyboard_beats") or []
        lines.append(f"## {v.get('variant_id', '')} ({v.get('platform', '')}, {v.get('language', '')})")
        if img_prompt:
            lines.append(f"- Image: {img_prompt}")
        if vid_prompt:
            lines.append(f"- Video: {vid_prompt}")
        if beats:
            lines.append("- Storyboard: " + " → ".join(beats))
        lines.append("")
    return "\n".join(lines)


def playbook_markdown(plan: dict[str, Any]) -> str:
    brand = plan.get("brand") or {}
    product = plan.get("product") or {}
    critic = plan.get("critic") or {}
    currency = product.get("currency", "USD")
    lines = [
        f"# Campaign Playbook — {product.get('product_name', 'Campaign')}",
        f"Brand: {brand.get('brand_name', '')} | Objective: {product.get('objective', '')} | "
        f"Budget: {product.get('monthly_budget', 0)} {currency}",
        f"Critic score: {critic.get('score', 0)}/100 | Passed: {critic.get('passed', True)} "
        f"(blockers: {critic.get('blockers_count', 0)}, revisions: {plan.get('revisions', 0)})",
        "",
        "## Funnel Budget Split / توزيع ميزانية القمع",
    ]
    for stage, data in (plan.get("funnel_budget_split") or {}).items():
        daily = data.get("daily_amount", round(float(data.get("amount", 0)) / 30.0, 2))
        lines.append(f"- **{stage}**: {data.get('percent', 0)}% ({data.get('amount', 0)} {currency}/mo · {daily}/day)")

    if plan.get("platform_budget_split"):
        lines += ["", "## Platform Budget Split / توزيع الميزانية حسب المنصة"]
        for pb in plan["platform_budget_split"]:
            warn = f" ⚠️ {pb['warning']}" if pb.get("warning") else ""
            lines.append(
                f"- **{pb['platform']}**: {pb['percent']}% ({pb['monthly_amount']} {currency}/mo · "
                f"{pb['daily_amount']}/day){warn}"
            )

    if plan.get("projected_kpis"):
        kpis = plan["projected_kpis"]
        lines += [
            "",
            "## Projected KPIs / مؤشرات الأداء المتوقعة",
            f"- Impressions: {kpis.get('estimated_impressions', 0):,} | Clicks: {kpis.get('estimated_clicks', 0):,}",
            f"- Est. Conversions: {kpis.get('estimated_conversions', 0)} | Est. Revenue: {kpis.get('projected_revenue', 0)} {currency}",
            f"- Est. CPA: {kpis.get('projected_cpa', 0)} {currency} | Est. ROAS: {kpis.get('projected_roas', 0)}x",
        ]

    if plan.get("personas"):
        lines += ["", "## Personas / الشخصيات المستهدفة"]
        for p in plan["personas"]:
            lines.append(f"- **{p.get('name', '')}**: {p.get('description', '')}")

    lines += ["", "## Angles / زوايا الرسائل"]
    for a in plan.get("angles") or []:
        lines.append(f"- **{a.get('angle', '')}**: {a.get('message_en', '')} / {a.get('message_ar', '')}")

    lines += ["", "## Ad Variants / نسخ الإعلانات"]
    for v in plan.get("variants") or []:
        lines += [
            f"### {v.get('variant_id', '')} ({v.get('platform', '')}, {v.get('language', '')}, {v.get('angle', '')})",
            f"- Hook: {v.get('hook', '')}",
            f"- Headline: {v.get('headline', '')}",
            f"- Primary text: {v.get('primary_text', '')}",
            f"- Description: {v.get('description', '')}",
            f"- CTA: {v.get('cta', '')}",
            f"- URL: {v.get('utm_url', '')}",
            "",
        ]

    lines += ["## A/B Hypotheses / فرضيات الاختبار"]
    for h in plan.get("ab_hypotheses") or []:
        lines.append(
            f"- **{h.get('test') or h.get('variable', '')}**: "
            f"{h.get('a') or h.get('variant_a', '')} vs {h.get('b') or h.get('variant_b', '')} "
            f"(metric: {h.get('metric') or h.get('primary_metric', '')})"
        )
    return "\n".join(lines) + "\n"


def campaign_svgs(
    plan: dict[str, Any],
    template: str = "bold_gradient",
    show_safe_zone: bool = False,
) -> dict[str, str]:
    """Generate square/story/landscape SVGs using real campaign copy (never leaking brand.tone)."""
    brand = plan.get("brand") or {}
    product = plan.get("product") or {}
    variants = plan.get("variants") or []
    preferred_lang = "ar" if brand.get("languages") == "ar" else "en"

    chosen_variant: dict[str, Any] | None = None
    for v in variants:
        if v.get("language") == preferred_lang:
            chosen_variant = v
            break
    if chosen_variant is None and variants:
        chosen_variant = variants[0]

    headline = (chosen_variant or {}).get("headline") or product.get("product_name") or "AdForge Campaign"
    subtext = (chosen_variant or {}).get("description") or product.get("description") or ""
    cta = (chosen_variant or {}).get("cta") or ("اطلب الآن" if preferred_lang == "ar" else "Shop Now")
    brand_display = (
        brand.get("brand_name_ar")
        if preferred_lang == "ar" and brand.get("brand_name_ar")
        else brand.get("brand_name", "(اسم متجرك)")
    )

    return render_svg_creatives(
        headline,
        brand_name=brand_display,
        cta=cta,
        offer=product.get("offer") or "",
        primary_color=brand.get("primary_color", "#0F172A"),
        secondary_color=brand.get("secondary_color", "#F59E0B"),
        accent_color=brand.get("accent_color", "#38BDF8"),
        subtext=subtext[:80],
        template=template,
        show_safe_zone=show_safe_zone,
    )


def preview_html(plan: dict[str, Any], template: str = "bold_gradient") -> str:
    """Render an XSS-safe, self-contained HTML preview (SVGs sandboxed via data-URI <img>)."""
    brand = plan.get("brand") or {}
    product = plan.get("product") or {}
    critic = plan.get("critic") or {}
    svgs = campaign_svgs(plan, template=template)
    is_ar = brand.get("languages") == "ar"
    direction = "rtl" if is_ar else "ltr"

    esc = html.escape
    svg_cards: list[str] = []
    for ratio_name, svg_xml in svgs.items():
        b64 = base64.b64encode(svg_xml.encode("utf-8")).decode("ascii")
        svg_cards.append(
            f'<figure class="card"><h3>{esc(ratio_name)}</h3>'
            f'<img src="data:image/svg+xml;base64,{b64}" alt="{esc(ratio_name)} creative" loading="lazy"/></figure>'
        )

    variant_rows: list[str] = []
    for v in plan.get("variants") or []:
        variant_rows.append(
            "<tr>"
            f"<td>{esc(str(v.get('variant_id', '')))}</td>"
            f"<td>{esc(str(v.get('platform', '')))}</td>"
            f"<td>{esc(str(v.get('language', '')))}</td>"
            f"<td>{esc(str(v.get('angle', '')))}</td>"
            f"<td><strong>{esc(str(v.get('headline', '')))}</strong><br/>"
            f"<small>{esc(str(v.get('primary_text', '')))}</small></td>"
            f"<td>{esc(str(v.get('cta', '')))}</td>"
            "</tr>"
        )

    title = f"AdForge Preview — {product.get('product_name', 'Campaign')}"
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{"ar" if is_ar else "en"}" dir="{direction}">\n'
        "<head><meta charset=\"utf-8\"/>"
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
        f"<title>{esc(title)}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;background:#0b1120;color:#e2e8f0;margin:0;padding:24px}"
        ".wrap{max-width:1120px;margin:0 auto}"
        "header{border-bottom:1px solid #1e293b;padding-bottom:16px;margin-bottom:24px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px;margin-bottom:28px}"
        ".card{background:#111827;border:1px solid #1f2937;border-radius:12px;padding:12px;margin:0}"
        ".card img{width:100%;height:auto;border-radius:8px;display:block}"
        "table{width:100%;border-collapse:collapse;background:#111827;border-radius:12px;overflow:hidden}"
        "th,td{padding:10px 12px;border-bottom:1px solid #1f2937;text-align:start;vertical-align:top}"
        "th{background:#1e293b;font-size:13px;text-transform:uppercase;letter-spacing:.04em}"
        "</style></head>\n"
        "<body><div class=\"wrap\">\n"
        "<header>"
        f"<h1>{esc(str(product.get('product_name', 'Campaign')))}</h1>"
        f"<p>{esc(str(brand.get('brand_name', '')))} · "
        f"Objective: {esc(str(product.get('objective', '')))} · "
        f"Critic: {esc(str(critic.get('score', 0)))}/100</p>"
        "</header>\n"
        f"<section class=\"grid\">{''.join(svg_cards)}</section>\n"
        "<section><h2>Ad Variants</h2>"
        "<table><thead><tr><th>ID</th><th>Platform</th><th>Lang</th><th>Angle</th><th>Copy</th><th>CTA</th></tr></thead>"
        f"<tbody>{''.join(variant_rows)}</tbody></table></section>\n"
        "</div></body></html>\n"
    )


def export_zip_bytes(plan: dict[str, Any], template: str = "bold_gradient") -> bytes:
    """Bundle all campaign assets + SHA-256 manifest.json into an in-memory ZIP."""
    files: dict[str, bytes] = {
        "playbook.md": playbook_markdown(plan).encode("utf-8"),
        "campaign.json": json.dumps(plan, ensure_ascii=False, indent=2).encode("utf-8"),
        "meta_ads.csv": meta_ads_csv(plan).encode("utf-8"),
        "google_ads.csv": google_ads_csv(plan).encode("utf-8"),
        "tiktok_ads.csv": tiktok_ads_csv(plan).encode("utf-8"),
        "snapchat_ads.csv": snapchat_ads_csv(plan).encode("utf-8"),
        "x_ads.csv": x_ads_csv(plan).encode("utf-8"),
        "prompt_pack.md": prompt_pack(plan).encode("utf-8"),
        "preview.html": preview_html(plan, template=template).encode("utf-8"),
    }
    for name, svg in campaign_svgs(plan, template=template).items():
        files[f"creatives/{name}.svg"] = svg.encode("utf-8")

    manifest = {
        "schema_version": plan.get("schema_version", "2.0"),
        "campaign_id": sanitize_campaign_id(str(plan.get("campaign_id", "export"))),
        "template": template,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files": {
            fname: {
                "size_bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
            for fname, content in sorted(files.items())
        },
    }
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname, content in files.items():
            zf.writestr(fname, content)
    return buffer.getvalue()


def export_bundle_zip(
    plan: dict[str, Any],
    out_dir: str | Path,
    template: str = "bold_gradient",
) -> Path:
    """Write campaign ZIP safely inside ``out_dir`` with strict path-traversal protection."""
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    safe_id = sanitize_campaign_id(str(plan.get("campaign_id", "export")))
    target = (out / f"campaign-{safe_id}.zip").resolve()
    if target.parent != out:
        raise ValueError(f"Unsafe export target path: {target}")
    target.write_bytes(export_zip_bytes(plan, template=template))
    return target
