"""Optimizer agent: safe CSV parsing, blended KPIs, budget reallocation, and Critic-audited Round 2."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

from agents.compliance import BANNED_CLAIMS, LIMITS, PLATFORM_SPECS, scrub_prohibited, smart_truncate
from agents.critic import audit_variants, revise_variants
from models.schemas import AdVariant, BrandKit, PerformanceMetrics, ProductBrief

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_CURRENCY_TOKEN_RE = re.compile(
    r"(?:USD|EUR|GBP|SAR|AED|KWD|QAR|BHD|OMR|EGP|JOD|ر\.س|د\.إ|ج\.م|[$€£¥₹])",
    re.IGNORECASE,
)

_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "variant_id": ("variant_id", "variant", "ad_id", "ad_name", "creative_id", "id"),
    "platform": ("platform", "channel", "network", "source", "placement"),
    "impressions": ("impressions", "impr", "imps", "views"),
    "clicks": ("clicks", "link_clicks", "outbound_clicks"),
    "spend": ("spend", "cost", "amount_spent", "ad_spend", "media_spend"),
    "conversions": ("conversions", "purchases", "orders", "results", "leads", "conv"),
    "revenue": (
        "revenue",
        "conversion_value",
        "purchase_value",
        "purchase_conversion_value",
        "total_conversion_value",
        "sales",
        "gross_revenue",
        "value",
    ),
}

_CANONICAL_BY_ALIAS: dict[str, str] = {
    alias: canonical
    for canonical, aliases in _COLUMN_ALIASES.items()
    for alias in aliases
}


def _normalize_header(name: str) -> str:
    cleaned = (name or "").lstrip("\ufeff").strip().lower()
    cleaned = re.sub(r"[\s\-]+", "_", cleaned)
    return _CANONICAL_BY_ALIAS.get(cleaned, cleaned)


def _parse_number(raw: Any, field: str, row_num: int, *, as_int: bool = False) -> int | float:
    if raw is None:
        return 0 if as_int else 0.0
    text = str(raw).strip()
    if not text or text in ("-", "—", "N/A", "n/a", "null", "None"):
        return 0 if as_int else 0.0
    text = text.translate(_ARABIC_DIGITS)
    text = _CURRENCY_TOKEN_RE.sub("", text)
    text = text.replace(",", "").replace(" ", "").replace("٬", "").replace("٫", ".")
    try:
        val = float(text)
    except ValueError as exc:
        raise ValueError(f"Row {row_num}: invalid numeric value for '{field}': {raw!r}") from exc
    if val < 0:
        raise ValueError(f"Row {row_num}: negative value not allowed for '{field}': {raw!r}")
    return int(round(val)) if as_int else val


def parse_metrics_csv_text(text: str, *, target_roas: float = 3.0) -> list[PerformanceMetrics]:
    """Parse raw CSV text strictly in-memory (NEVER touches the filesystem)."""
    if not isinstance(text, str):
        raise ValueError("CSV text must be a string")
    cleaned = text.lstrip("\ufeff").strip()
    if not cleaned:
        raise ValueError("CSV content is empty")

    reader = csv.reader(io.StringIO(cleaned))
    try:
        raw_headers = next(reader)
    except StopIteration as exc:
        raise ValueError("CSV content has no header row") from exc

    headers = [_normalize_header(h) for h in raw_headers]
    if not any(h in ("variant_id", "impressions", "clicks", "spend", "revenue") for h in headers):
        raise ValueError(
            "CSV header does not contain recognizable performance columns "
            "(expected e.g. variant_id, platform, impressions, clicks, spend, conversions, revenue)"
        )

    rows: list[PerformanceMetrics] = []
    for row_num, raw_row in enumerate(reader, start=2):
        if not raw_row or not any(cell.strip() for cell in raw_row):
            continue
        mapped: dict[str, str] = {}
        for idx, col_name in enumerate(headers):
            if idx < len(raw_row) and col_name:
                mapped[col_name] = raw_row[idx]
        variant_id = (mapped.get("variant_id") or "").strip() or f"variant-{row_num - 1}"
        platform = (mapped.get("platform") or "").strip()
        metrics = PerformanceMetrics(
            variant_id=variant_id,
            platform=platform,
            impressions=int(_parse_number(mapped.get("impressions"), "impressions", row_num, as_int=True)),
            clicks=int(_parse_number(mapped.get("clicks"), "clicks", row_num, as_int=True)),
            spend=float(_parse_number(mapped.get("spend"), "spend", row_num, as_int=False)),
            conversions=float(_parse_number(mapped.get("conversions"), "conversions", row_num, as_int=False)),
            revenue=float(_parse_number(mapped.get("revenue"), "revenue", row_num, as_int=False)),
        ).compute(target_roas=target_roas)
        rows.append(metrics)

    if not rows:
        raise ValueError("CSV contains no data rows")
    return rows


def parse_metrics_csv_file(path: str | Path, *, target_roas: float = 3.0) -> list[PerformanceMetrics]:
    """Explicitly read and parse a CSV metrics file from disk."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Metrics CSV file not found: {file_path}")
    text = file_path.read_text(encoding="utf-8-sig")
    return parse_metrics_csv_text(text, target_roas=target_roas)


def parse_metrics_csv(source: str | Path, *, target_roas: float = 3.0) -> list[PerformanceMetrics]:
    """Safe parser accepting either a Path/file path or raw CSV text (no >255-char crash)."""
    if isinstance(source, Path):
        return parse_metrics_csv_file(source, target_roas=target_roas)
    raw = str(source)
    if "\n" not in raw and "\r" not in raw and "," not in raw and 0 < len(raw) <= 240:
        candidate = Path(raw)
        try:
            if candidate.is_file():
                return parse_metrics_csv_file(candidate, target_roas=target_roas)
        except OSError:
            pass
    return parse_metrics_csv_text(raw, target_roas=target_roas)


def _build_budget_reallocation(metrics: list[PerformanceMetrics]) -> list[dict[str, Any]]:
    action_rules = {
        "scale": (25, "High ROAS & strong CTR — scale budget while expanding winning creative angle"),
        "hold": (0, "Healthy performance — maintain spend and monitor frequency"),
        "refresh": (-25, "Creative fatigue detected (high impressions, low CTR) — shift spend to fresh hooks"),
        "pause": (-50, "Underperforming ROAS/CTR — cut spend and reallocate to proven winners"),
        "gather_data": (0, "Insufficient sample size — keep in learning phase before making cuts"),
    }
    table: list[dict[str, Any]] = []
    for m in metrics:
        delta_pct, rationale = action_rules.get(m.action, (0, "Monitor performance"))
        rec_spend = round(max(0.0, m.spend * (1.0 + delta_pct / 100.0)), 2)
        table.append(
            {
                "variant_id": m.variant_id,
                "platform": m.platform,
                "classification": m.classification,
                "action": m.action,
                "current_spend": round(m.spend, 2),
                "budget_delta_percent": delta_pct,
                "recommended_delta_percent": delta_pct,
                "recommended_spend": rec_spend,
                "rationale": rationale,
            }
        )
    return table


def _normalize_platform(raw: str) -> str:
    val = (raw or "").strip().lower()
    if val in PLATFORM_SPECS:
        return val
    aliases = {
        "meta": "meta_feed",
        "facebook": "meta_feed",
        "instagram": "meta_reels",
        "reels": "meta_reels",
        "google": "google_search",
        "search": "google_search",
        "twitter": "x",
        "snap": "snapchat",
    }
    return aliases.get(val, "meta_feed")


def _generate_round2_variants(
    metrics: list[PerformanceMetrics],
    *,
    campaign_plan: dict[str, Any] | None = None,
    llm: Any = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    brand: BrandKit | None = None
    product: ProductBrief | None = None
    existing_by_id: dict[str, dict[str, Any]] = {}

    if isinstance(campaign_plan, dict):
        if isinstance(campaign_plan.get("brand"), dict):
            try:
                brand = BrandKit(**campaign_plan["brand"])
            except Exception:
                brand = None
        if isinstance(campaign_plan.get("product"), dict):
            try:
                product = ProductBrief(**campaign_plan["product"])
            except Exception:
                product = None
        for v in campaign_plan.get("variants") or []:
            if isinstance(v, dict) and v.get("variant_id"):
                existing_by_id[str(v["variant_id"])] = v

    product_name = product.product_name if product else "your product"
    brand_name = brand.brand_name if brand else "your store"
    banned = BANNED_CLAIMS + list(brand.forbidden_claims if brand else [])

    # Prioritize winners to scale, plus fatigued variants needing immediate refresh (or top variant if none)
    winners = [m for m in metrics if m.classification == "winner"]
    fatigued = [m for m in metrics if m.classification == "fatigued"]
    targets = winners + fatigued
    if not targets:
        targets = metrics[:2]

    ad_variants_for_audit: list[AdVariant] = []
    round2_meta: list[dict[str, Any]] = []

    for m in targets:
        orig = existing_by_id.get(m.variant_id, {})
        platform = _normalize_platform(orig.get("platform") or m.platform)
        lang = orig.get("language") if orig.get("language") in ("en", "ar") else "en"
        limits = LIMITS.get(platform, {"hook": 60, "headline": 40, "primary_text": 220, "description": 90})
        no_excl = bool(PLATFORM_SPECS.get(platform, {}).get("no_exclamation_in_headline", False))

        if m.classification == "winner":
            hook_en = f"Back by popular demand: {product_name}"
            hook_ar = f"الأكثر طلبًا: اكتشف {product_name}"
            recommendation = "Scale budget +25% and test fresh opening hook while keeping core winning angle"
            angle = "social-proof"
        elif m.classification == "fatigued":
            hook_en = f"Fresh angle: why shoppers switch to {product_name}"
            hook_ar = f"زاوية جديدة: لماذا يختار العملاء {product_name}؟"
            recommendation = "Refresh thumb-stop hook and visual framing immediately to combat ad fatigue"
            angle = "transformation"
        else:
            hook_en = f"See what sets {product_name} apart today"
            hook_ar = f"اكتشف ما يميّز {product_name} اليوم"
            recommendation = "Iterate hook and offer positioning, then retest with a fresh audience slice"
            angle = "pain-point"

        hook = smart_truncate(scrub_prohibited(hook_ar if lang == "ar" else hook_en, banned), limits.get("hook", 60))
        raw_hl = (
            f"اكتشف {product_name}" if lang == "ar" else f"Try {product_name} Today"
        )
        headline = smart_truncate(scrub_prohibited(raw_hl, banned), limits.get("headline", 30))
        if no_excl:
            headline = headline.replace("!", "")

        raw_primary = (
            f"{hook_ar}. جودة عملية من {brand_name} مع شحن سريع."
            if lang == "ar"
            else f"{hook_en}. Trusted quality from {brand_name} with fast delivery."
        )
        primary_text = smart_truncate(scrub_prohibited(raw_primary, banned), limits.get("primary_text", 220))
        raw_desc = (
            f"اطلب {product_name} الآن من {brand_name}."
            if lang == "ar"
            else f"Order {product_name} today from {brand_name}."
        )
        description = smart_truncate(scrub_prohibited(raw_desc, banned), limits.get("description", 90))
        cta = "اطلب الآن" if lang == "ar" else "Shop Now"

        ad_v = AdVariant(
            variant_id=f"{m.variant_id}-r2",
            platform=platform,  # type: ignore[arg-type]
            language=lang,  # type: ignore[arg-type]
            angle=angle,
            hook="" if platform == "google_search" else hook,
            headline=headline,
            primary_text=primary_text,
            description=description,
            cta=cta,
            utm_url=orig.get("utm_url", ""),
        )
        ad_variants_for_audit.append(ad_v)
        round2_meta.append(
            {
                "based_on": m.variant_id,
                "classification_basis": m.classification,
                "action": m.action,
                "hook_en": smart_truncate(scrub_prohibited(hook_en, banned), 60),
                "hook_ar": smart_truncate(scrub_prohibited(hook_ar, banned), 60),
                "recommendation": recommendation,
                "metrics": {
                    "ctr": m.ctr,
                    "cpc": m.cpc,
                    "cpa": m.cpa,
                    "roas": m.roas,
                    "cvr": m.cvr,
                    "cpm": m.cpm,
                    "aov": m.aov,
                },
            }
        )

    # Audit & auto-revise Round 2 variants through Critic
    critic = audit_variants(ad_variants_for_audit, brand)
    if not critic.passed:
        ad_variants_for_audit = revise_variants(
            ad_variants_for_audit,
            brand,
            report=critic,
            product=product,
            llm=llm,
        )
        critic = audit_variants(ad_variants_for_audit, brand)

    round2: list[dict[str, Any]] = []
    for ad_v, meta in zip(ad_variants_for_audit, round2_meta):
        round2.append(
            {
                "variant_id": ad_v.variant_id,
                "platform": ad_v.platform,
                "language": ad_v.language,
                "angle": ad_v.angle,
                "headline": ad_v.headline,
                "primary_text": ad_v.primary_text,
                "description": ad_v.description,
                "cta": ad_v.cta,
                "based_on": meta["based_on"],
                "classification_basis": meta["classification_basis"],
                "action": meta["action"],
                "hook_en": meta["hook_en"],
                "hook_ar": meta["hook_ar"],
                "recommendation": meta["recommendation"],
                "metrics": meta["metrics"],
            }
        )
    return round2, critic.model_dump()


def _build_optimization_result(
    metrics: list[PerformanceMetrics],
    *,
    campaign_plan: dict[str, Any] | None = None,
    llm: Any = None,
    target_roas: float = 3.0,
) -> dict[str, Any]:
    total_impressions = sum(m.impressions for m in metrics)
    total_clicks = sum(m.clicks for m in metrics)
    total_spend = round(sum(m.spend for m in metrics), 2)
    total_conversions = round(sum(m.conversions for m in metrics), 2)
    total_revenue = round(sum(m.revenue for m in metrics), 2)

    blended_ctr = round(min(1.0, total_clicks / total_impressions), 6) if total_impressions else 0.0
    blended_cpc = round(total_spend / total_clicks, 4) if total_clicks else 0.0
    blended_cpa = round(total_spend / total_conversions, 4) if total_conversions else 0.0
    blended_roas = round(total_revenue / total_spend, 4) if total_spend else 0.0
    blended_cvr = round(total_conversions / total_clicks, 6) if total_clicks else 0.0
    blended_cpm = round((total_spend / total_impressions) * 1000.0, 4) if total_impressions else 0.0
    blended_aov = round(total_revenue / total_conversions, 4) if total_conversions else 0.0

    round2, round2_critic = _generate_round2_variants(metrics, campaign_plan=campaign_plan, llm=llm)
    reallocation = _build_budget_reallocation(metrics)

    return {
        "campaign_id": (campaign_plan or {}).get("campaign_id", "") if isinstance(campaign_plan, dict) else "",
        "target_roas": target_roas,
        "metrics": [m.model_dump() for m in metrics],
        "summary": {
            "variants": len(metrics),
            "winners": sum(1 for m in metrics if m.classification == "winner"),
            "fatigued": sum(1 for m in metrics if m.classification == "fatigued"),
            "underperforming": sum(1 for m in metrics if m.classification == "underperforming"),
            "learning": sum(1 for m in metrics if m.classification == "learning"),
            "total_impressions": total_impressions,
            "total_clicks": total_clicks,
            "total_spend": total_spend,
            "total_conversions": total_conversions,
            "total_revenue": total_revenue,
            "blended_ctr": blended_ctr,
            "blended_cpc": blended_cpc,
            "blended_cpa": blended_cpa,
            "blended_roas": blended_roas,
            "blended_cvr": blended_cvr,
            "blended_cpm": blended_cpm,
            "blended_aov": blended_aov,
        },
        "budget_reallocation": reallocation,
        "round2_variants": round2,
        "round2_critic": round2_critic,
    }


def optimize_csv_text(
    text: str,
    *,
    campaign_plan: dict[str, Any] | None = None,
    llm: Any = None,
    target_roas: float = 3.0,
) -> dict[str, Any]:
    """Optimize campaign metrics directly from CSV text (strictly LFI-free)."""
    metrics = parse_metrics_csv_text(text, target_roas=target_roas)
    return _build_optimization_result(metrics, campaign_plan=campaign_plan, llm=llm, target_roas=target_roas)


def optimize(
    source: str | Path,
    *,
    campaign_plan: dict[str, Any] | None = None,
    llm: Any = None,
    target_roas: float = 3.0,
) -> dict[str, Any]:
    """Optimize campaign metrics from a file path or raw CSV string."""
    metrics = parse_metrics_csv(source, target_roas=target_roas)
    return _build_optimization_result(metrics, campaign_plan=campaign_plan, llm=llm, target_roas=target_roas)
