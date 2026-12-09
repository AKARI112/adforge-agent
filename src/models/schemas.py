"""Pydantic domain schemas for the multi-agent campaign studio."""
from __future__ import annotations

import ipaddress
import math
import re
import unicodedata
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
HEX3_RE = re.compile(r"^#[0-9A-Fa-f]{3}$")
CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
_UNSAFE_URL_CHARS = frozenset('<>"\'`{}|\\^')

Language = Literal["en", "ar", "bilingual"]
Objective = Literal["awareness", "traffic", "conversions"]
Platform = Literal["meta_feed", "meta_reels", "tiktok", "snapchat", "google_search", "x"]


def _check_hex(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Invalid hex color: {value!r} (expected #RGB or #RRGGBB)")
    cleaned = value.strip()
    if HEX3_RE.match(cleaned):
        cleaned = "#" + "".join(ch * 2 for ch in cleaned[1:])
    if not HEX_RE.match(cleaned):
        raise ValueError(f"Invalid hex color: {value!r} (expected #RGB or #RRGGBB)")
    return cleaned.upper()


def _is_valid_host_label_char(ch: str) -> bool:
    if ch == "-":
        return True
    cat = unicodedata.category(ch)
    return bool(cat) and cat[0] in ("L", "N", "M")


def _is_valid_hostname(hostname: str | None) -> bool:
    if not hostname:
        return False
    host = hostname.strip().lower()
    if not host or len(host) > 253:
        return False
    if host == "localhost":
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    check_host = host[:-1] if host.endswith(".") else host
    if "." not in check_host:
        return False
    parts = check_host.split(".")
    for part in parts:
        if not part or len(part) > 63:
            return False
        if part.startswith("-") or part.endswith("-"):
            return False
        if not all(_is_valid_host_label_char(ch) for ch in part):
            return False
    return True


def _validate_parsed_authority(parsed: Any, raw_value: str) -> None:
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"URL contains an invalid port: {raw_value!r}") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"URL port must be between 1 and 65535: {raw_value!r}")
    try:
        hostname = parsed.hostname
    except ValueError as exc:
        raise ValueError(f"URL contains an invalid hostname: {raw_value!r}") from exc
    if not _is_valid_hostname(hostname):
        raise ValueError(f"URL must contain a valid hostname: {raw_value!r}")


def _validate_http_url(value: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Invalid URL: {value!r}")
    raw = value.strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("URL must not be empty")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch in _UNSAFE_URL_CHARS for ch in raw):
        raise ValueError(
            f"Invalid URL (whitespace, control, or unsafe characters not allowed): {value!r}"
        )
    if raw.startswith("//"):
        raise ValueError(f"Protocol-relative URLs are not allowed: {value!r}")
    if "://" in raw:
        parsed = urlparse(raw)
        if parsed.scheme.lower() not in ("http", "https"):
            raise ValueError(f"URL must use http:// or https:// scheme: {value!r}")
        _validate_parsed_authority(parsed, value)
        return raw
    authority = raw.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if ":" in authority:
        raise ValueError(f"URL must use http:// or https:// scheme: {value!r}")
    candidate = f"https://{raw}"
    parsed = urlparse(candidate)
    _validate_parsed_authority(parsed, value)
    return candidate


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return []


def _dedup_clean(values: Any) -> list[str]:
    items = _as_list(values)
    if not items:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _extract_markets(raw_value: Any) -> list[str]:
    if not raw_value:
        return []
    text = str(raw_value).strip()
    if not text:
        return []
    if text.startswith("(") and text.endswith(")"):
        return [text]
    return [part.strip() for part in text.split(",") if part.strip()]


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
    brand_name_ar: str = ""
    brand_name_en: str = ""
    visual_style: str = "clean, modern, high-contrast product photography"
    voice_dos: list[str] = Field(default_factory=list)
    voice_donts: list[str] = Field(default_factory=list)
    example_phrases_en: list[str] = Field(default_factory=list)
    example_phrases_ar: list[str] = Field(default_factory=list)
    brand_values: list[str] = Field(default_factory=list)
    default_currency: str = "USD"
    compliance_rules: list[str] = Field(default_factory=list)
    extended_data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("primary_color", "secondary_color", "accent_color")
    @classmethod
    def _validate_colors(cls, value: str) -> str:
        return _check_hex(value)

    @field_validator("website_url")
    @classmethod
    def _validate_website_url(cls, value: str) -> str:
        return _validate_http_url(value, allow_empty=True)

    @classmethod
    def from_template_dict(cls, data: dict[str, Any]) -> "BrandKit":
        """Accept both flat BrandKit dicts and the root brand_kit_bilingual.json template shape."""
        identity = data.get("identity") if isinstance(data.get("identity"), dict) else {}
        audience = data.get("audience") if isinstance(data.get("audience"), dict) else {}
        voice = data.get("voice_and_tone") if isinstance(data.get("voice_and_tone"), dict) else {}
        visual = data.get("visual_identity") if isinstance(data.get("visual_identity"), dict) else {}
        colors = visual.get("colors") if isinstance(visual.get("colors"), dict) else {}
        operations = data.get("operations") if isinstance(data.get("operations"), dict) else {}
        compliance = data.get("compliance") if isinstance(data.get("compliance"), dict) else {}

        def resolve_color(key: str, top_key: str, default: str) -> str:
            nested_val = colors.get(key)
            if nested_val is not None:
                try:
                    return _check_hex(str(nested_val))
                except ValueError:
                    pass
            top_val = data.get(top_key)
            if top_val is not None and str(top_val).strip():
                return str(top_val)
            return default

        raw_lang = str(data.get("languages") or data.get("language") or "bilingual").strip().lower()
        lang: Language = raw_lang if raw_lang in ("en", "ar", "bilingual") else "bilingual"  # type: ignore[assignment]

        personality = voice.get("personality_en") or voice.get("personality_ar") or []
        tone = (
            data.get("tone")
            or (", ".join(_dedup_clean(personality)) if personality else "")
            or "friendly and confident"
        )
        target_audience = (
            data.get("target_audience")
            or audience.get("primary_en")
            or audience.get("primary_ar")
            or "online shoppers"
        )
        visual_style = (
            data.get("visual_style")
            or visual.get("photography_en")
            or visual.get("photography_ar")
            or "clean, modern, high-contrast product photography"
        )

        if data.get("target_markets"):
            target_markets = _dedup_clean(data.get("target_markets"))
        else:
            target_markets = _dedup_clean(
                _extract_markets(identity.get("market_en")) + _extract_markets(identity.get("market_ar"))
            )

        if data.get("brand_values"):
            brand_values = _dedup_clean(data.get("brand_values"))
        else:
            brand_values = _dedup_clean(
                _as_list(identity.get("brand_values_en")) + _as_list(identity.get("brand_values_ar"))
            )

        if data.get("voice_dos"):
            voice_dos = _dedup_clean(data.get("voice_dos"))
        else:
            voice_dos = _dedup_clean(_as_list(voice.get("do_en")) + _as_list(voice.get("do_ar")))

        if data.get("voice_donts"):
            voice_donts = _dedup_clean(data.get("voice_donts"))
        else:
            voice_donts = _dedup_clean(_as_list(voice.get("dont_en")) + _as_list(voice.get("dont_ar")))

        example_phrases_en = _dedup_clean(data.get("example_phrases_en") or voice.get("example_phrases_en") or [])
        example_phrases_ar = _dedup_clean(data.get("example_phrases_ar") or voice.get("example_phrases_ar") or [])

        if data.get("compliance_rules"):
            compliance_rules = _dedup_clean(data.get("compliance_rules"))
        else:
            compliance_rules = _dedup_clean(
                _as_list(compliance.get("rules_en")) + _as_list(compliance.get("rules_ar"))
            )

        forbidden_claims = _dedup_clean(
            _as_list(data.get("forbidden_claims")) + _as_list(data.get("forbidden_words"))
        )

        raw_currency = str(data.get("default_currency") or "").strip()
        if raw_currency:
            default_currency = raw_currency.upper()
        else:
            op_currency = str(operations.get("currency") or "").strip()
            default_currency = op_currency.upper() if CURRENCY_RE.match(op_currency) else "USD"

        website_url = str(
            data.get("website_url")
            or identity.get("website_url")
            or operations.get("website_url")
            or ""
        ).strip()

        raw_ext = data.get("extended_data")
        extended_data: dict[str, Any] = dict(raw_ext) if isinstance(raw_ext, dict) else {}
        for section in (
            "_meta",
            "identity",
            "audience",
            "voice_and_tone",
            "visual_identity",
            "messaging",
            "channels",
            "operations",
            "compliance",
        ):
            if section in data and data[section] is not None:
                extended_data[section] = data[section]

        return cls(
            brand_name=str(data.get("brand_name") or "(اسم متجرك) | (Your Store Name)"),
            tone=str(tone),
            primary_color=resolve_color("primary", "primary_color", "#111827"),
            secondary_color=resolve_color("secondary", "secondary_color", "#F59E0B"),
            accent_color=resolve_color("accent", "accent_color", "#2563EB"),
            target_markets=target_markets,
            target_audience=str(target_audience),
            languages=lang,
            forbidden_claims=forbidden_claims,
            website_url=website_url,
            brand_name_ar=str(data.get("brand_name_ar") or identity.get("brand_name_ar") or ""),
            brand_name_en=str(data.get("brand_name_en") or identity.get("brand_name_en") or ""),
            visual_style=str(visual_style),
            voice_dos=voice_dos,
            voice_donts=voice_donts,
            example_phrases_en=example_phrases_en,
            example_phrases_ar=example_phrases_ar,
            brand_values=brand_values,
            default_currency=default_currency,
            compliance_rules=compliance_rules,
            extended_data=extended_data,
        )

    @classmethod
    def from_brand_profile(cls, profile: Any) -> "BrandKit":
        """Convert a BrandProfile dataclass or dict without importing tools.brand_memory."""
        if isinstance(profile, dict):
            getter = profile.get
        else:
            getter = lambda key, default=None: getattr(profile, key, default)  # noqa: E731

        raw_lang = str(getter("language") or getter("languages") or "bilingual").strip().lower()
        lang: Language = raw_lang if raw_lang in ("en", "ar", "bilingual") else "bilingual"  # type: ignore[assignment]
        forbidden = getter("forbidden_words")
        if forbidden is None:
            forbidden = getter("forbidden_claims") or []

        return cls(
            brand_name=str(getter("brand_name") or "(اسم متجرك) | (Your Store Name)"),
            tone=str(getter("tone") or "friendly and confident"),
            target_audience=str(getter("target_audience") or "online shoppers"),
            forbidden_claims=_dedup_clean(forbidden),
            visual_style=str(
                getter("visual_style") or "clean, modern, high-contrast product photography"
            ),
            languages=lang,
        )

    def to_brand_profile(self) -> Any:
        """Convert this BrandKit to a BrandProfile dataclass (lazy import to prevent cycles)."""
        from tools.brand_memory import BrandProfile

        return BrandProfile(
            brand_name=self.brand_name,
            tone=self.tone,
            target_audience=self.target_audience,
            forbidden_words=list(self.forbidden_claims),
            visual_style=self.visual_style,
            language=self.languages,
        )


class ProductBrief(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    product_name: str = "(اسم منتجك) | (Your Product Name)"
    description: str = ""
    price: float | None = Field(default=None, ge=0)
    currency: str = "USD"
    unique_selling_points: list[str] = Field(default_factory=list)
    offer: str = ""
    discount_percent: float | None = Field(default=None, ge=0, le=95)
    landing_page_url: str = "https://example.com/product"
    objective: Objective = "conversions"
    monthly_budget: float = Field(default=1500.0, ge=0)
    category: str = ""
    target_cpa: float | None = Field(default=None, ge=0)
    target_roas: float | None = Field(default=None, ge=0)
    guarantee: str = ""
    shipping_offer: str = ""
    social_proof: str = ""

    @field_validator("product_name")
    @classmethod
    def _validate_product_name(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("product_name must not be empty or whitespace")
        return value.strip()

    @field_validator("landing_page_url")
    @classmethod
    def _validate_landing_page_url(cls, value: str) -> str:
        return _validate_http_url(value, allow_empty=False)


class Persona(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str = ""
    segment: str = ""
    description: str = ""
    pain_points: list[str] = Field(default_factory=list)
    objections: list[str] = Field(default_factory=list)
    buying_triggers: list[str] = Field(default_factory=list)
    markets: list[str] = Field(default_factory=list)
    objective: str = ""
    preferred_platforms: list[str] = Field(default_factory=list)


class MessagingAngle(BaseModel):
    model_config = ConfigDict(extra="allow")

    angle: str = ""
    funnel_stage: str = "TOF"
    message_en: str = ""
    message_ar: str = ""
    proof_point: str = ""


class ABHypothesis(BaseModel):
    model_config = ConfigDict(extra="allow")

    test: str = ""
    a: str = ""
    b: str = ""
    metric: str = ""
    test_id: str = ""
    variable: str = ""
    hypothesis: str = ""
    variant_a: str = ""
    variant_b: str = ""
    primary_metric: str = ""
    target_lift_percent: float = 15.0

    @model_validator(mode="after")
    def _sync_legacy_and_v2_fields(self) -> "ABHypothesis":
        if self.test and not self.variable:
            self.variable = self.test
        elif self.variable and not self.test:
            self.test = self.variable

        if self.a and not self.variant_a:
            self.variant_a = self.a
        elif self.variant_a and not self.a:
            self.a = self.variant_a

        if self.b and not self.variant_b:
            self.variant_b = self.b
        elif self.variant_b and not self.b:
            self.b = self.variant_b

        if self.metric and not self.primary_metric:
            self.primary_metric = self.metric
        elif self.primary_metric and not self.metric:
            self.metric = self.primary_metric
        elif not self.metric and not self.primary_metric:
            self.metric = "CTR"
            self.primary_metric = "CTR"
        return self


class FunnelStageBudget(BaseModel):
    model_config = ConfigDict(extra="allow")

    percent: int | float = 0
    amount: float = 0.0
    daily_amount: float = 0.0
    objective_note: str = ""


class PlatformBudget(BaseModel):
    model_config = ConfigDict(extra="allow")

    platform: str = ""
    percent: float = 0.0
    monthly_amount: float = 0.0
    daily_amount: float = 0.0
    learning_phase_ok: bool = True
    warning: str = ""


class MediaPromptPack(BaseModel):
    model_config = ConfigDict(extra="allow")

    image_prompt: dict[str, Any] = Field(default_factory=dict)
    video_prompt: dict[str, Any] | None = None
    language: str = "en"


class CriticIssue(BaseModel):
    model_config = ConfigDict(extra="allow")

    severity: Literal["blocker", "warning", "info"] = "warning"
    category: str = "policy"
    variant_id: str = ""
    field: str = ""
    message: str = ""
    suggestion: str = ""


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
    media_prompt: dict[str, Any] | MediaPromptPack = Field(default_factory=dict)
    video_storyboard_beats: list[str] = Field(default_factory=list)
    storyboard: list[str] = Field(default_factory=list)
    video_prompt: dict[str, Any] | str | None = None
    funnel_stage: Literal["TOF", "MOF", "BOF"] = "TOF"
    persona: str = ""
    headlines: list[str] = Field(default_factory=list)
    descriptions: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)
    display_paths: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sync_media_aliases(self) -> "AdVariant":
        if self.video_storyboard_beats and not self.storyboard:
            self.storyboard = list(self.video_storyboard_beats)
        elif self.storyboard and not self.video_storyboard_beats:
            self.video_storyboard_beats = list(self.storyboard)
        if self.video_prompt is None:
            mp = self.media_prompt
            if isinstance(mp, dict) and mp.get("video_prompt"):
                self.video_prompt = mp["video_prompt"]
            elif isinstance(mp, MediaPromptPack) and mp.video_prompt:
                self.video_prompt = mp.video_prompt
        return self


class CriticReport(BaseModel):
    score: int = Field(default=100, ge=0, le=100)
    passed: bool = True
    policy_flags: list[str] = Field(default_factory=list)
    char_limit_violations: list[str] = Field(default_factory=list)
    revision_instructions: list[str] = Field(default_factory=list)
    issues: list[CriticIssue] = Field(default_factory=list)
    variant_scores: dict[str, int] = Field(default_factory=dict)
    rubric: dict[str, int] = Field(default_factory=dict)
    blockers_count: int = Field(default=0, ge=0)


class CampaignPlan(BaseModel):
    campaign_id: str = ""
    brand: BrandKit = Field(default_factory=BrandKit)
    product: ProductBrief = Field(default_factory=ProductBrief)
    strategy: dict[str, Any] = Field(default_factory=dict)
    personas: list[Persona] = Field(default_factory=list)
    angles: list[MessagingAngle] = Field(default_factory=list)
    ab_hypotheses: list[ABHypothesis] = Field(default_factory=list)
    funnel_budget_split: dict[str, FunnelStageBudget] = Field(default_factory=dict)
    variants: list[AdVariant] = Field(default_factory=list)
    critic: CriticReport = Field(default_factory=CriticReport)
    trace: list[dict[str, Any]] = Field(default_factory=list)
    revisions: int = Field(default=0, ge=0)
    provider: str = "mock"
    model_name: str = ""
    platform_budget_split: list[PlatformBudget] = Field(default_factory=list)
    projected_kpis: dict[str, Any] = Field(default_factory=dict)
    telemetry: dict[str, Any] = Field(default_factory=dict)
    schema_version: str = "2.0"


class PerformanceMetrics(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    variant_id: str
    platform: str = ""
    impressions: int = Field(default=0, ge=0)
    clicks: int = Field(default=0, ge=0)
    spend: float = Field(default=0.0, ge=0)
    conversions: float = Field(default=0.0, ge=0)
    revenue: float = Field(default=0.0, ge=0)
    ctr: float = 0.0
    cpc: float = 0.0
    cpa: float = 0.0
    roas: float = 0.0
    cvr: float = 0.0
    cpm: float = 0.0
    aov: float = 0.0
    sample_sufficient: bool = False
    classification: str = "underperforming"
    action: Literal["scale", "hold", "refresh", "pause", "gather_data"] = "gather_data"

    def compute(
        self,
        target_roas: float = 3.0,
        min_impressions: int = 500,
        min_clicks: int = 15,
    ) -> "PerformanceMetrics":
        if (
            isinstance(target_roas, bool)
            or not isinstance(target_roas, (int, float))
            or not math.isfinite(target_roas)
            or target_roas <= 0
        ):
            raise ValueError("target_roas must be a finite positive number")

        self.ctr = round(min(1.0, self.clicks / self.impressions), 6) if self.impressions else 0.0
        self.cpc = round(self.spend / self.clicks, 4) if self.clicks else 0.0
        self.cpa = round(self.spend / self.conversions, 4) if self.conversions else 0.0
        self.roas = round(self.revenue / self.spend, 4) if self.spend else 0.0
        self.cvr = round(self.conversions / self.clicks, 6) if self.clicks else 0.0
        self.cpm = round((self.spend / self.impressions) * 1000.0, 4) if self.impressions else 0.0
        self.aov = round(self.revenue / self.conversions, 4) if self.conversions else 0.0

        self.sample_sufficient = (
            self.impressions >= min_impressions and self.clicks >= min_clicks
        ) or (self.impressions >= 10_000 and self.ctr < 0.01)

        if not self.sample_sufficient:
            self.classification = "learning"
            self.action = "gather_data"
        elif self.roas > 0 and (
            (self.roas >= target_roas and self.ctr >= 0.02)
            or (self.roas >= target_roas * 1.25 and self.ctr >= 0.01)
        ):
            self.classification = "winner"
            self.action = "scale"
        elif self.impressions >= 10_000 and self.ctr < 0.01:
            self.classification = "fatigued"
            self.action = "refresh"
        else:
            self.classification = "underperforming"
            if self.roas >= target_roas * 0.7:
                self.action = "hold"
            elif self.roas >= 1.0 and self.ctr >= 0.015:
                self.action = "refresh"
            else:
                self.action = "pause"
        return self
