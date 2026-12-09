"""Strategist agent: personas, angles, A/B hypotheses, funnel budget."""
from __future__ import annotations

from models.schemas import BrandKit, ProductBrief

ANGLES = ["pain-point", "transformation", "social-proof", "urgency"]


def build_strategy(brand: BrandKit, product: ProductBrief) -> dict:
    budget = product.monthly_budget or 0
    split = {"TOF": 0.5, "MOF": 0.3, "BOF": 0.2}
    return {
        "personas": [
            {"name": "Primary buyer", "description": brand.target_audience,
             "markets": brand.target_markets, "objective": product.objective},
            {"name": "Comparison shopper",
             "description": "Researches alternatives and reviews before buying",
             "markets": brand.target_markets, "objective": product.objective},
        ],
        "angles": [
            {"angle": "pain-point", "message_en": f"Still struggling without {product.product_name}?",
             "message_ar": f"لسّا تعاني بدون {product.product_name}؟"},
            {"angle": "transformation", "message_en": f"See the difference {product.product_name} makes",
             "message_ar": f"شوف الفرق مع {product.product_name}"},
            {"angle": "social-proof", "message_en": "Loved by happy customers",
             "message_ar": "يحبه عملاؤنا"},
            {"angle": "urgency", "message_en": product.offer or "Limited-time offer",
             "message_ar": product.offer or "عرض لفترة محدودة"},
        ],
        "ab_hypotheses": [
            {"test": "hook", "a": "pain-point hook", "b": "transformation hook",
             "metric": "CTR"},
            {"test": "creative", "a": "product close-up", "b": "lifestyle scene",
             "metric": "CPA"},
            {"test": "cta", "a": "Shop Now", "b": "Learn More", "metric": "conversion rate"},
        ],
        "funnel_budget_split": {
            stage: {"percent": int(pct * 100), "amount": round(budget * pct, 2)}
            for stage, pct in split.items()
        },
    }
