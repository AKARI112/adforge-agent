"""product_analyzer tool: structured positioning from raw product specs/ideas.

Deterministic heuristics so it works fully offline (mock mode). When a live
LLM provider is configured, the agent layer can enrich these results.
"""
from __future__ import annotations

import re

_CATEGORY_HINTS: dict[str, list[str]] = {
    "beauty & skincare": ["serum", "skin", "cream", "oil", "بشرة", "سيروم", "كريم"],
    "home & kitchen": ["kitchen", "lamp", "organizer", "home", "مطبخ", "منزل", "منظم"],
    "fitness & health": ["fitness", "yoga", "protein", "health", "رياضة", "صحة"],
    "fashion": ["bag", "shoes", "watch", "fashion", "حقيبة", "حذاء", "ساعة"],
    "electronics": ["charger", "wireless", "smart", "usb", "شاحن", "ذكي"],
    "pet supplies": ["pet", "cat", "dog", "قط", "كلب"],
}

_PAIN_POINTS: dict[str, list[str]] = {
    "beauty & skincare": [
        "Products that promise results but irritate sensitive skin",
        "Complicated multi-step routines that are hard to maintain",
    ],
    "home & kitchen": [
        "Cluttered spaces and wasted time looking for everyday items",
        "Flimsy products that break within weeks",
    ],
    "fitness & health": [
        "No time or motivation for long gym sessions",
        "Generic programs that ignore individual goals",
    ],
    "fashion": [
        "Trendy pieces that look cheap and wear out fast",
        "Sizing and quality uncertainty when buying online",
    ],
    "electronics": [
        "Dead batteries and slow charging at the worst moment",
        "Too many cables and incompatible accessories",
    ],
    "pet supplies": [
        "Mess, odour and constant cleaning at home",
        "Worrying whether products are safe for the pet",
    ],
}
_DEFAULT_PAIN = [
    "Paying premium prices for products that underdeliver",
    "Lack of trustworthy reviews and clear product information",
]


def _detect_category(text: str) -> str:
    lowered = text.lower()
    best, best_hits = "general e-commerce", 0
    for category, hints in _CATEGORY_HINTS.items():
        hits = sum(1 for h in hints if h in lowered)
        if hits > best_hits:
            best, best_hits = category, hits
    return best


def _features(description: str, features: list[str] | None) -> list[str]:
    if features:
        return [f.strip() for f in features if f.strip()]
    parts = re.split(r"[.;\n•\-]", description)
    cleaned = [p.strip() for p in parts if len(p.strip()) > 12]
    return cleaned[:5] or [description.strip()]


def analyze_product(
    product_name: str,
    description: str = "",
    price: float | None = None,
    features: list[str] | None = None,
    target_audience: str = "",
) -> dict:
    """Return structured positioning, USPs, pricing tiers and pain points."""
    if not product_name.strip():
        raise ValueError("product_name is required")
    feats = _features(description, features)
    category = _detect_category(f"{product_name} {description}")
    base = float(price) if price else 49.0
    audience = target_audience or "value-conscious online shoppers"
    return {
        "product_name": product_name.strip(),
        "category": category,
        "positioning": (
            f"{product_name.strip()} is positioned as a premium yet accessible "
            f"{category} solution for {audience}, competing on proven results "
            f"and everyday convenience rather than price alone."
        ),
        "usp": [
            f"Designed specifically for {audience}",
            *[f"Key benefit: {f}" for f in feats[:3]],
            "Backed by clear usage guidance in Arabic and English",
        ],
        "features": feats,
        "customer_pain_points": _PAIN_POINTS.get(category, _DEFAULT_PAIN),
        "pricing_tiers": [
            {"tier": "Starter", "price": round(base, 2), "includes": "1 unit"},
            {
                "tier": "Most Popular",
                "price": round(base * 1.8, 2),
                "includes": "2 units (save 10%)",
            },
            {
                "tier": "Best Value",
                "price": round(base * 2.4, 2),
                "includes": "3 units + free shipping (save 20%)",
            },
        ],
        "marketing_angles": [
            "Problem → solution transformation story",
            "Before/after social proof and user testimonials",
            "Limited-time bundle offer with free shipping",
            "Expert/creator demonstration in under 30 seconds",
        ],
        "target_audience": audience,
    }
