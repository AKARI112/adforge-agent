"""Pydantic domain schemas for the multi-agent campaign studio."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
Language = Literal["en", "ar", "bilingual"]
Objective = Literal["awareness", "traffic", "conversions"]
Platform = Literal["meta_feed", "meta_reels", "tiktok", "snapchat", "google_search"]


def _check_hex(value: str) -> str:
    if not HEX_RE.match(value or ""):
        raise ValueError(f"Invalid hex color: {value!r} (expected #RRGGBB)")
    return value.upper()


class BrandKit(BaseModel):
    brand_name: str = "(اسم متجرك) | (Your Store Name)"
    tone: str = "friendly and confident"
    primary_color: str = "#111827"
    secondary_color: str = "#F59E0B"
    accent_color: str = "#2563EB"
    target_markets: list[str] = Field(default_factory=list)
    target_audience: str = "online shoppers"
    languages: Language = "bilingual"
    forbidden_claims: list[str] = Field(default_factory=list)
    website_url: str = ""

    _hex = field_validator("primary_color", "secondary_color", "accent_color")(
        classmethod(lambda cls, v: _check_hex(v))
    )

    @classmethod
    def from_template_dict(cls, data: dict) -> "BrandKit":
        """Accept the root brand_kit_bilingual.json template shape too."""
        colors = (data.get("visual_identity") or {}).get("colors") or {}
        def color(key, default):
            v = colors.get(key) or default
            return v if HEX_RE.match(str(v)) else default
        lang = data.get("language") or data.get("languages") or "bilingual"
        if lang not in ("en", "ar", "bilingual"):
            lang = "bilingual"
        return cls(
            brand_name=data.get("brand_name") or "(اسم متجرك) | (Your Store Name)",
            tone=data.get("tone") or "friendly and confident",
            primary_color=color("primary", data.get("primary_color") or "#111827"),
            secondary_color=color("secondary", data.get("secondary_color") or "#F59E0B"),
            accent_color=color("accent", data.get("accent_color") or "#2563EB"),
            target_markets=data.get("target_markets") or [],
            target_audience=data.get("target_audience") or "online shoppers",
            languages=lang,
            forbidden_claims=data.get("forbidden_claims") or data.get("forbidden_words") or [],
            website_url=data.get("website_url") or "",
        )


class ProductBrief(BaseModel):
    product_name: str = "(اسم منتجك) | (Your Product Name)"
    description: str = ""
    price: float | None = None
    currency: str = "USD"
    unique_selling_points: list[str] = Field(default_factory=list)
    offer: str = ""
    discount_percent: float | None = None
    landing_page_url: str = "https://example.com/product"
    objective: Objective = "conversions"
    monthly_budget: float = 1500.0


class AdVariant(BaseModel):
    variant_id: str
    platform: Platform
    language: Literal["en", "ar"] = "en"
    angle: str = "pain-point"
    hook: str = ""
    headline: str = ""
    primary_text: str = ""
    description: str = ""
    cta: str = "Shop Now"
    utm_url: str = ""
    media_prompt: dict = Field(default_factory=dict)
    video_storyboard_beats: list[str] = Field(default_factory=list)


class CriticReport(BaseModel):
    score: int = Field(default=100, ge=0, le=100)
    passed: bool = True
    policy_flags: list[str] = Field(default_factory=list)
    char_limit_violations: list[str] = Field(default_factory=list)
    revision_instructions: list[str] = Field(default_factory=list)


class CampaignPlan(BaseModel):
    campaign_id: str = ""
    brand: BrandKit = Field(default_factory=BrandKit)
    product: ProductBrief = Field(default_factory=ProductBrief)
    personas: list[dict] = Field(default_factory=list)
    angles: list[dict] = Field(default_factory=list)
    ab_hypotheses: list[dict] = Field(default_factory=list)
    funnel_budget_split: dict = Field(default_factory=dict)
    variants: list[AdVariant] = Field(default_factory=list)
    critic: CriticReport = Field(default_factory=CriticReport)
    trace: list[dict] = Field(default_factory=list)
    revisions: int = 0


class PerformanceMetrics(BaseModel):
    variant_id: str
    platform: str = ""
    impressions: int = 0
    clicks: int = 0
    spend: float = 0.0
    conversions: float = 0.0
    revenue: float = 0.0
    ctr: float = 0.0
    cpc: float = 0.0
    cpa: float = 0.0
    roas: float = 0.0
    classification: str = "underperforming"

    def compute(self) -> "PerformanceMetrics":
        self.ctr = round(self.clicks / self.impressions, 6) if self.impressions else 0.0
        self.cpc = round(self.spend / self.clicks, 4) if self.clicks else 0.0
        self.cpa = round(self.spend / self.conversions, 4) if self.conversions else 0.0
        self.roas = round(self.revenue / self.spend, 4) if self.spend else 0.0
        if self.roas >= 3 and self.ctr >= 0.02:
            self.classification = "winner"
        elif self.impressions >= 10000 and self.ctr < 0.01:
            self.classification = "fatigued"
        else:
            self.classification = "underperforming"
        return self
