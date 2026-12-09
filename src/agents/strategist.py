"""Strategist agent: objective-driven personas, bilingual angles, budget splits, and KPI projections."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agents.compliance import has_arabic
from models.schemas import (
    ABHypothesis,
    BrandKit,
    FunnelStageBudget,
    MessagingAngle,
    Persona,
    PlatformBudget,
    ProductBrief,
)
from tools.product_analyzer import analyze_product

ANGLES = ["pain-point", "transformation", "social-proof", "urgency"]
DEFAULT_PLATFORMS = ["meta_feed", "meta_reels", "tiktok", "snapchat", "google_search"]
ALL_PLATFORMS = ["meta_feed", "meta_reels", "tiktok", "snapchat", "google_search", "x"]

# Objective-driven TOF / MOF / BOF splits
OBJECTIVE_FUNNEL_SPLITS: dict[str, dict[str, float]] = {
    "awareness": {"TOF": 0.65, "MOF": 0.25, "BOF": 0.10},
    "traffic": {"TOF": 0.45, "MOF": 0.35, "BOF": 0.20},
    "conversions": {"TOF": 0.25, "MOF": 0.30, "BOF": 0.45},
}

_FUNNEL_NOTES: dict[str, dict[str, str]] = {
    "awareness": {
        "TOF": "Maximize broad reach, thumb-stop hooks, and brand recall",
        "MOF": "Educate engaged viewers on product differentiation",
        "BOF": "Capture early high-intent visitors with light retargeting",
    },
    "traffic": {
        "TOF": "Drive qualified discovery clicks to product landing page",
        "MOF": "Retarget engaged browsers with comparison & value proof",
        "BOF": "Convert cart/product viewers with direct offer",
    },
    "conversions": {
        "TOF": "Acquire high-intent cold prospects with strong problem/solution hooks",
        "MOF": "Overcome objections with social proof, guarantees, and demos",
        "BOF": "Close warm retargeting audiences with urgency and direct offers",
    },
}

# Relative platform weights per objective
_OBJECTIVE_PLATFORM_WEIGHTS: dict[str, dict[str, float]] = {
    "awareness": {
        "meta_feed": 1.0,
        "meta_reels": 1.35,
        "tiktok": 1.4,
        "snapchat": 1.2,
        "google_search": 0.55,
        "x": 0.9,
    },
    "traffic": {
        "meta_feed": 1.25,
        "meta_reels": 1.05,
        "tiktok": 1.0,
        "snapchat": 0.85,
        "google_search": 1.3,
        "x": 1.05,
    },
    "conversions": {
        "meta_feed": 1.3,
        "meta_reels": 1.15,
        "tiktok": 1.0,
        "snapchat": 0.85,
        "google_search": 1.4,
        "x": 0.75,
    },
}

LEARNING_PHASE_MIN_DAILY_BUDGET = 15.0


class _LLMStrategyPayload(BaseModel):
    personas: list[Persona] = Field(default_factory=list)
    angles: list[MessagingAngle] = Field(default_factory=list)
    ab_hypotheses: list[ABHypothesis] = Field(default_factory=list)


def _compute_platform_budget_split(
    budget: float,
    objective: str,
    platforms: list[str],
) -> list[dict[str, Any]]:
    chosen = [p for p in platforms if p in ALL_PLATFORMS] or list(DEFAULT_PLATFORMS)
    weights_map = _OBJECTIVE_PLATFORM_WEIGHTS.get(objective, _OBJECTIVE_PLATFORM_WEIGHTS["conversions"])
    raw_weights = [weights_map.get(p, 1.0) for p in chosen]
    total_weight = sum(raw_weights) or 1.0

    results: list[dict[str, Any]] = []
    remaining_pct = 100.0
    for idx, (platform, weight) in enumerate(zip(chosen, raw_weights)):
        if idx == len(chosen) - 1:
            pct = round(max(0.0, remaining_pct), 2)
        else:
            pct = round((weight / total_weight) * 100.0, 2)
            remaining_pct -= pct
        monthly = round(budget * (pct / 100.0), 2)
        daily = round(monthly / 30.0, 2)
        learning_ok = daily >= LEARNING_PHASE_MIN_DAILY_BUDGET
        warning = (
            ""
            if learning_ok
            else (
                f"Daily spend ({daily:.2f}/day) on {platform} is below the recommended "
                f"{LEARNING_PHASE_MIN_DAILY_BUDGET:.0f}/day learning-phase threshold; "
                "consider consolidating platforms or raising budget."
            )
        )
        results.append(
            PlatformBudget(
                platform=platform,
                percent=pct,
                monthly_amount=monthly,
                daily_amount=daily,
                learning_phase_ok=learning_ok,
                warning=warning,
            ).model_dump()
        )
    return results


def _compute_projected_kpis(product: ProductBrief, budget: float) -> dict[str, Any]:
    objective = product.objective
    benchmarks = {
        "awareness": {"cpm": 6.5, "ctr": 0.014, "cvr": 0.015},
        "traffic": {"cpm": 9.0, "ctr": 0.022, "cvr": 0.022},
        "conversions": {"cpm": 12.0, "ctr": 0.020, "cvr": 0.035},
    }.get(objective, {"cpm": 12.0, "ctr": 0.020, "cvr": 0.035})

    cpm = benchmarks["cpm"]
    ctr = benchmarks["ctr"]
    cvr = benchmarks["cvr"]
    aov = float(product.price) if product.price and product.price > 0 else 65.0

    impressions = int(round((budget / cpm) * 1000.0)) if budget > 0 else 0
    clicks = int(round(impressions * ctr))
    conversions = round(clicks * cvr, 2)
    projected_revenue = round(conversions * aov, 2)
    projected_cpa = round(budget / conversions, 2) if conversions > 0 else 0.0
    projected_roas = round(projected_revenue / budget, 2) if budget > 0 else 0.0

    return {
        "currency": product.currency,
        "monthly_budget": round(budget, 2),
        "estimated_cpm": cpm,
        "estimated_ctr": ctr,
        "estimated_cvr": cvr,
        "estimated_impressions": impressions,
        "estimated_clicks": clicks,
        "estimated_conversions": conversions,
        "estimated_aov": round(aov, 2),
        "projected_revenue": projected_revenue,
        "projected_cpa": projected_cpa,
        "projected_roas": projected_roas,
        "target_cpa": product.target_cpa,
        "target_roas": product.target_roas or 3.0,
    }


def _deterministic_strategy(
    brand: BrandKit,
    product: ProductBrief,
    analysis: dict[str, Any],
    chosen_platforms: list[str],
) -> dict[str, Any]:
    budget = float(product.monthly_budget or 0.0)
    objective = product.objective
    split = OBJECTIVE_FUNNEL_SPLITS.get(objective, OBJECTIVE_FUNNEL_SPLITS["conversions"])
    notes = _FUNNEL_NOTES.get(objective, _FUNNEL_NOTES["conversions"])

    pains_en = analysis.get("customer_pain_points") or [
        "Paying premium prices for products that underdeliver",
        "Lack of trustworthy reviews before buying online",
    ]
    pains_ar = analysis.get("customer_pain_points_ar") or [
        "منتجات لا تحقق القيمة المتوقعة مقابل السعر",
        "غياب المعلومات الواضحة والتجارب الموثوقة قبل الشراء",
    ]
    usps = product.unique_selling_points or analysis.get("features") or analysis.get("usp") or []
    top_usp = usps[0] if usps else f"Reliable quality from {brand.brand_name}"
    proof = product.social_proof or "Verified customer reviews & repeat buyers"
    guarantee = product.guarantee or "Hassle-free returns & fast support"
    shipping = product.shipping_offer or "Fast tracked delivery"

    personas = [
        Persona(
            name="Primary Solution Seeker",
            segment="Core ICP / Active Problem Solver",
            description=brand.target_audience,
            pain_points=pains_en[:2],
            objections=["Will this actually work for my daily routine?", "Is it worth the price?"],
            buying_triggers=[top_usp, guarantee],
            markets=list(brand.target_markets),
            objective=objective,
            preferred_platforms=chosen_platforms[:3],
        ).model_dump(),
        Persona(
            name="Comparison Shopper",
            segment="Mid-Funnel Evaluator",
            description="Researches alternatives, ingredients/specs, and verified reviews before purchasing",
            pain_points=[pains_en[-1], "Unclear specs and hidden shipping costs"],
            objections=["How does this compare to cheaper alternatives?", "Is checkout trustworthy?"],
            buying_triggers=[proof, shipping],
            markets=list(brand.target_markets),
            objective=objective,
            preferred_platforms=[p for p in ("google_search", "meta_feed", "x") if p in chosen_platforms]
            or chosen_platforms[:2],
        ).model_dump(),
        Persona(
            name="Convenience & Offer-Driven Buyer",
            segment="High-Intent Impulse / Retargeting",
            description="Prefers quick mobile checkout, bundle savings, and fast local delivery",
            pain_points=["Slow delivery times", "Complicated ordering process"],
            objections=["Will delivery take too long?", "Can I exchange or return easily?"],
            buying_triggers=[product.offer or "Bundle & save offer", shipping, guarantee],
            markets=list(brand.target_markets),
            objective=objective,
            preferred_platforms=[p for p in ("meta_reels", "tiktok", "snapchat") if p in chosen_platforms]
            or chosen_platforms[:2],
        ).model_dump(),
    ]

    raw_offer = (product.offer or "").strip()
    offer_en = raw_offer if (raw_offer and not has_arabic(raw_offer)) else (
        f"Save {int(product.discount_percent)}% today"
        if product.discount_percent
        else "Limited-time launch offer"
    )
    offer_ar = raw_offer if (raw_offer and has_arabic(raw_offer)) else (
        f"وفر {int(product.discount_percent)}٪ اليوم"
        if product.discount_percent
        else "عرض إطلاق لفترة محدودة"
    )

    angles = [
        MessagingAngle(
            angle="pain-point",
            funnel_stage="TOF",
            message_en=f"Tired of {pains_en[0].lower()}? Meet {product.product_name}.",
            message_ar=f"تعبت من {pains_ar[0]}؟ جرّب {product.product_name} الآن.",
            proof_point=top_usp,
        ).model_dump(),
        MessagingAngle(
            angle="transformation",
            funnel_stage="TOF",
            message_en=f"Upgrade your daily routine with {product.product_name} — {top_usp}.",
            message_ar=f"ارتقِ بتجربتك اليومية مع {product.product_name} بجودة تثق بها.",
            proof_point=analysis.get("positioning", ""),
        ).model_dump(),
        MessagingAngle(
            angle="social-proof",
            funnel_stage="MOF",
            message_en=f"See why shoppers choose {product.product_name}: {proof}.",
            message_ar=f"اكتشف لماذا يختار العملاء {product.product_name} كل يوم.",
            proof_point=proof,
        ).model_dump(),
        MessagingAngle(
            angle="urgency",
            funnel_stage="BOF",
            message_en=f"{offer_en} on {product.product_name} — {shipping}.",
            message_ar=f"{offer_ar} على {product.product_name} مع شحن سريع.",
            proof_point=guarantee,
        ).model_dump(),
    ]

    ab_hypotheses = [
        ABHypothesis(
            test_id="ab-1",
            test="hook",
            variable="hook",
            a="pain-point hook",
            b="transformation hook",
            metric="CTR",
            hypothesis="Leading with a concrete customer pain point will outperform generic benefit hooks on thumb-stop CTR.",
            target_lift_percent=20.0,
        ).model_dump(),
        ABHypothesis(
            test_id="ab-2",
            test="creative",
            variable="creative",
            a="product close-up with offer badge",
            b="UGC lifestyle demonstration",
            metric="CPA",
            hypothesis="Authentic UGC demonstration will reduce CPA on vertical social placements compared to static studio shots.",
            target_lift_percent=15.0,
        ).model_dump(),
        ABHypothesis(
            test_id="ab-3",
            test="cta",
            variable="cta",
            a="Shop Now",
            b="Claim Offer",
            metric="conversion rate",
            hypothesis="Offer-anchored CTA copy will lift landing-page conversion rate for BOF retargeting audiences.",
            target_lift_percent=12.0,
        ).model_dump(),
    ]

    funnel_budget_split = {
        stage: FunnelStageBudget(
            percent=int(round(pct * 100)),
            amount=round(budget * pct, 2),
            daily_amount=round((budget * pct) / 30.0, 2),
            objective_note=notes.get(stage, ""),
        ).model_dump()
        for stage, pct in split.items()
    }

    platform_budget_split = _compute_platform_budget_split(budget, objective, chosen_platforms)
    projected_kpis = _compute_projected_kpis(product, budget)

    return {
        "personas": personas,
        "angles": angles,
        "ab_hypotheses": ab_hypotheses,
        "funnel_budget_split": funnel_budget_split,
        "platform_budget_split": platform_budget_split,
        "projected_kpis": projected_kpis,
        "analysis": analysis,
    }


def build_strategy(
    brand: BrandKit,
    product: ProductBrief,
    platforms: list[str] | None = None,
    llm: Any = None,
) -> dict[str, Any]:
    """Build an objective-driven bilingual campaign strategy, optionally enriched by a live LLM."""
    chosen = [p for p in (platforms or DEFAULT_PLATFORMS) if p in ALL_PLATFORMS] or list(DEFAULT_PLATFORMS)
    analysis = analyze_product(
        product_name=product.product_name or "(اسم منتجك)",
        description=product.description,
        price=product.price,
        features=product.unique_selling_points or None,
        target_audience=brand.target_audience,
        currency=product.currency,
        category=product.category,
    )
    strategy = _deterministic_strategy(brand, product, analysis, chosen)

    if llm is not None and getattr(llm, "name", "mock") != "mock" and hasattr(llm, "complete_structured"):
        prompt = (
            f"Create a performance-marketing strategy for product '{product.product_name}' "
            f"by brand '{brand.brand_name}' (category: {analysis['category']}, objective: {product.objective}, "
            f"markets: {brand.target_markets}, languages: {brand.languages}, budget: {product.monthly_budget} {product.currency}).\n"
            f"USPs: {product.unique_selling_points or analysis['usp']}\n"
            f"Offer: {product.offer}\n"
            "Return 3 grounded personas, 4 bilingual angles (pain-point, transformation, social-proof, urgency) "
            "with separate message_en and message_ar, and 3 A/B hypotheses."
        )
        fallback_payload = _LLMStrategyPayload(
            personas=[Persona(**p) for p in strategy["personas"]],
            angles=[MessagingAngle(**a) for a in strategy["angles"]],
            ab_hypotheses=[ABHypothesis(**h) for h in strategy["ab_hypotheses"]],
        )
        try:
            enriched, usage = llm.complete_structured(
                prompt,
                _LLMStrategyPayload,
                system="You are a senior MENA & global performance marketing strategist.",
                fallback_fn=lambda: fallback_payload,
                max_repair_attempts=2,
            )
            if len(enriched.personas) >= 2:
                strategy["personas"] = [p.model_dump() for p in enriched.personas[:4]]
            if len(enriched.angles) >= 2:
                strategy["angles"] = [a.model_dump() for a in enriched.angles[:6]]
            if len(enriched.ab_hypotheses) >= 2:
                strategy["ab_hypotheses"] = [h.model_dump() for h in enriched.ab_hypotheses[:5]]
            strategy["_llm_usage"] = usage.to_dict() if hasattr(usage, "to_dict") else {}
        except Exception:
            pass

    return strategy
