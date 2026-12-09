"""Critic agent: deterministic policy, character-limit and quality checks."""
from __future__ import annotations

import re

from models.schemas import AdVariant, BrandKit, CriticReport

LIMITS = {  # platform -> field -> max chars
    "google_search": {"headline": 30, "description": 90},
    "meta_feed": {"hook": 60, "headline": 40, "primary_text": 220},
    "meta_reels": {"hook": 60, "headline": 40, "primary_text": 220},
    "tiktok": {"hook": 60, "headline": 50, "primary_text": 220},
    "snapchat": {"hook": 60, "headline": 40, "primary_text": 220},
}
BANNED_CLAIMS = [
    "guaranteed results", "100% effective", "miracle", "cure", "click here!!!",
    "you won't believe", "نتائج مضمونة", "فعّال 100%", "معجزة", "يعالج", "يشفي",
]


def audit_variants(variants: list[AdVariant], brand: BrandKit | None = None) -> CriticReport:
    flags: list[str] = []
    violations: list[str] = []
    instructions: list[str] = []
    banned = BANNED_CLAIMS + list(brand.forbidden_claims if brand else [])
    for v in variants:
        for field, limit in LIMITS.get(v.platform, {}).items():
            value = getattr(v, field, "") or ""
            if len(value) > limit:
                violations.append(
                    f"{v.variant_id}: {field} is {len(value)} chars (limit {limit})")
                instructions.append(f"Shorten {field} of {v.variant_id} to <= {limit} chars")
        blob = f"{v.hook} {v.headline} {v.primary_text} {v.description}".lower()
        for claim in banned:
            if claim and claim.lower() in blob:
                flags.append(f"{v.variant_id}: prohibited claim {claim!r}")
                instructions.append(f"Remove prohibited claim {claim!r} from {v.variant_id}")
        if not v.cta.strip():
            flags.append(f"{v.variant_id}: missing CTA")
            instructions.append(f"Add a CTA to {v.variant_id}")
    score = max(0, 100 - 8 * len(violations) - 12 * len(flags))
    return CriticReport(score=score, passed=score >= 85, policy_flags=flags,
                        char_limit_violations=violations,
                        revision_instructions=sorted(set(instructions)))


def revise_variants(variants: list[AdVariant],
                    brand: BrandKit | None = None) -> list[AdVariant]:
    """Auto-revise: enforce limits and strip prohibited claims."""
    banned = BANNED_CLAIMS + list(brand.forbidden_claims if brand else [])
    revised = []
    for v in variants:
        data = v.model_dump()
        for field, limit in LIMITS.get(v.platform, {}).items():
            if len(data.get(field) or "") > limit:
                data[field] = data[field][:limit].rstrip()
        for field in ("hook", "headline", "primary_text", "description"):
            text = data.get(field) or ""
            for claim in banned:
                text = re.sub(re.escape(claim), "", text, flags=re.IGNORECASE)
            data[field] = re.sub(r"\s{2,}", " ", text).strip(" .") or data[field][:30]
        if not data["cta"].strip():
            data["cta"] = "اطلب الآن" if v.language == "ar" else "Shop Now"
        revised.append(AdVariant(**data))
    return revised
