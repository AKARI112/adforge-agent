"""Creative agent: strategy-aware, platform-native bilingual ad variants & media prompt packs."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from agents.compliance import (
    BANNED_CLAIMS,
    LIMITS,
    PLATFORM_SPECS,
    has_arabic,
    scrub_prohibited,
    smart_truncate,
)
from generators.utm_builder import build_utm_url, slugify
from models.schemas import AdVariant, BrandKit, ProductBrief

DEFAULT_PLATFORMS = ["meta_feed", "meta_reels", "tiktok", "snapchat", "google_search"]
PLATFORMS = ["meta_feed", "meta_reels", "tiktok", "snapchat", "google_search", "x"]
ANGLE_CYCLE = ["pain-point", "transformation", "social-proof", "urgency"]
_ANGLE_FUNNEL: dict[str, str] = {
    "pain-point": "TOF",
    "transformation": "TOF",
    "social-proof": "MOF",
    "urgency": "BOF",
}


class _LLMCreativeCopy(BaseModel):
    hook: str = ""
    headline: str = ""
    primary_text: str = ""
    description: str = ""
    cta: str = ""
    headlines: list[str] = Field(default_factory=list)
    descriptions: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)


def _brand_display_name(brand: BrandKit, lang: str) -> str:
    if lang == "ar" and getattr(brand, "brand_name_ar", "").strip():
        return brand.brand_name_ar.strip()
    if lang == "en" and getattr(brand, "brand_name_en", "").strip():
        return brand.brand_name_en.strip()
    return brand.brand_name.strip() or ("(اسم متجرك)" if lang == "ar" else "(Your Store Name)")


def _safe_text(text: str, banned: list[str], limit: int | None = None, *, no_excl: bool = False) -> str:
    cleaned = scrub_prohibited(text, banned)
    if no_excl:
        cleaned = cleaned.replace("!", "")
    if limit is not None:
        cleaned = smart_truncate(cleaned, limit)
    return cleaned


def _media_prompt(brand: BrandKit, product: ProductBrief, platform: str, lang: str, angle: str) -> dict[str, Any]:
    spec = PLATFORM_SPECS.get(platform, {})
    vertical = bool(spec.get("vertical", False))
    visual_style = brand.visual_style or "clean, modern, high-contrast product photography"

    if platform == "google_search":
        return {
            "image_prompt": {
                "subject": product.product_name,
                "camera": "clean studio packshot for search image extension",
                "lighting": "even studio daylight",
                "mood": f"{brand.tone}, trustworthy",
                "aspect_ratio": "1:1",
                "prompt": (
                    f"Clean square product packshot of {product.product_name} on neutral background, "
                    f"{visual_style}, no text overlay"
                ),
            },
            "video_prompt": None,
            "language": lang,
        }

    aspect = "9:16" if vertical else ("16:9" if platform == "x" else "1:1")
    image_prompt = {
        "subject": product.product_name,
        "camera": "vertical handheld close-up" if vertical else "crisp eye-level editorial shot",
        "lighting": "soft natural daylight",
        "mood": f"{brand.tone}, authentic, high-contrast",
        "aspect_ratio": aspect,
        "brand_palette": [brand.primary_color, brand.secondary_color, brand.accent_color],
        "prompt": (
            f"{aspect} {visual_style} featuring {product.product_name} ({angle} angle), "
            f"brand accent {brand.secondary_color}, crisp lighting, space for headline overlay"
        ),
    }

    video_prompt: dict[str, Any] | None = None
    if vertical:
        video_prompt = {
            "subject": product.product_name,
            "camera": "handheld 9:16 UGC framing with quick 2-second cuts",
            "lighting": "bright natural indoor daylight",
            "mood": f"{brand.tone}, energetic, thumb-stopping",
            "aspect_ratio": "9:16",
            "duration_seconds": 20,
            "safe_zone": "Keep text inside middle 60% vertical safe zone (avoid top 14% and bottom 22% UI overlays)",
            "prompt": (
                f"20s 9:16 vertical UGC video for {platform} showcasing {product.product_name} "
                f"with a {angle} hook in the first 3 seconds, on-screen {'Arabic RTL' if lang == 'ar' else 'English'} captions, "
                "and clear product demo"
            ),
        }

    return {
        "image_prompt": image_prompt,
        "video_prompt": video_prompt,
        "language": lang,
    }


def _extract_angle_copy(
    brand: BrandKit,
    product: ProductBrief,
    platform: str,
    lang: str,
    angle: str,
    strategy: dict[str, Any] | None,
    banned: list[str],
) -> dict[str, Any]:
    name = product.product_name.strip()
    bname = _brand_display_name(brand, lang)
    limits = LIMITS.get(platform, {"hook": 60, "headline": 40, "primary_text": 220, "description": 90})
    no_excl = bool(PLATFORM_SPECS.get(platform, {}).get("no_exclamation_in_headline", False))

    raw_offer = (product.offer or "").strip()
    usps = [u.strip() for u in (product.unique_selling_points or []) if str(u).strip()]
    usp = usps[0] if usps else ""
    proof = (product.social_proof or "").strip()
    shipping = (product.shipping_offer or "").strip()
    guarantee = (product.guarantee or "").strip()

    # Pull angle proof / strategy text if available
    strat_angle: dict[str, Any] = {}
    if strategy:
        for a in strategy.get("angles") or []:
            if isinstance(a, dict) and a.get("angle") == angle:
                strat_angle = a
                break

    if lang == "ar":
        offer_ar = raw_offer if (raw_offer and has_arabic(raw_offer)) else (
            f"خصم {int(product.discount_percent)}٪ اليوم" if product.discount_percent else "عرض خاص لفترة محدودة"
        )
        usp_ar = usp if (usp and has_arabic(usp)) else "جودة عملية تثق بها كل يوم"
        proof_ar = proof if (proof and has_arabic(proof)) else "اختيار مفضل لدى عملائنا"
        ship_ar = shipping if (shipping and has_arabic(shipping)) else "شحن سريع وموثوق"

        templates = {
            "pain-point": {
                "hook": f"تعبت من الحلول التقليدية؟ جرّب {name}",
                "headline": f"ودّع العناء مع {name}" if platform != "google_search" else f"{name} لحل عملي",
                "primary_text": f"تعبت من المنتجات التي لا تفي بوعودها؟ {name} من {bname} يمنحك {usp_ar}. {offer_ar}.",
                "description": f"{name} — {usp_ar}. {ship_ar}.",
                "cta": "اطلب الآن",
            },
            "transformation": {
                "hook": f"شوف الفرق الحقيقي مع {name}",
                "headline": f"ارتقِ بيومك مع {name}" if platform != "google_search" else f"جرّب {name} اليوم",
                "primary_text": f"طوّر روتينك اليومي مع {name} من {bname}. تصميم مدروس و{usp_ar} لتجربة أسهل كل يوم.",
                "description": f"اكتشف الفرق مع {name} من {bname} — {offer_ar}.",
                "cta": "اكتشف المزيد",
            },
            "social-proof": {
                "hook": f"لماذا يختار العملاء {name}؟",
                "headline": f"الأكثر طلبًا: {name}" if platform != "google_search" else f"{name} بتقييم عالٍ",
                "primary_text": f"{proof_ar}. انضم إلى عملاء {bname} واستمتع بـ {name} مع {ship_ar}.",
                "description": f"{proof_ar} — اطلب {name} الآن من {bname}.",
                "cta": "تسوق الآن",
            },
            "urgency": {
                "hook": f"{offer_ar} على {name}",
                "headline": f"عرض خاص: {name}" if platform != "google_search" else f"عرض {name} اليوم",
                "primary_text": f"لا تفوّت الفرصة: {offer_ar} على {name} من {bname} مع {ship_ar}. الكمية محدودة.",
                "description": f"{offer_ar} على {name} — اطلب الآن قبل نفاد الكمية.",
                "cta": "احصل على العرض",
            },
        }
        chosen = templates.get(angle, templates["pain-point"])

        headlines_rsa = [
            f"{name} من {bname}",
            f"اطلب {name} اليوم",
            f"عرض {name} الخاص",
            f"{name} بجودة عالية",
        ]
        descriptions_rsa = [
            f"اكتشف {name} من {bname}. {usp_ar} مع {ship_ar}.",
            f"{offer_ar} على {name}. تجربة شراء آمنة واسترجاع سهل.",
        ]
        keywords = [name, f"شراء {name}", f"{name} {bname}", f"أفضل {name}"]
        hashtags = [f"#{slugify(name).replace('-', '_')}", "#تسوق_أونلاين", "#عروض"]
        display_paths = ["منتجات", "عروض"]
        beats = (
            [
                f"[0-3ث] خطاف بصري: {chosen['hook']}",
                f"[3-8ث] عرض المشكلة اليومية وتقديم {name} كحل عملي",
                f"[8-15ث] استعراض الاستخدام الفعلي وميزة: {usp_ar}",
                f"[15-20ث] دعوة واضحة للطلب: {chosen['cta']} ({offer_ar})",
            ]
            if PLATFORM_SPECS.get(platform, {}).get("vertical")
            else []
        )
    else:
        offer_en = raw_offer if (raw_offer and not has_arabic(raw_offer)) else (
            f"Save {int(product.discount_percent)}% today" if product.discount_percent else "Limited-time launch offer"
        )
        usp_en = usp if (usp and not has_arabic(usp)) else "everyday performance built to last"
        proof_en = proof if (proof and not has_arabic(proof)) else "Trusted by verified shoppers"
        ship_en = shipping if (shipping and not has_arabic(shipping)) else "Fast tracked shipping"
        guar_en = guarantee if (guarantee and not has_arabic(guarantee)) else "Easy returns"

        templates = {
            "pain-point": {
                "hook": f"Tired of settling? Meet {name}",
                "headline": f"Upgrade with {name}" if platform != "google_search" else f"{name} Official Store",
                "primary_text": (
                    f"Done with options that fall short? {name} by {bname} delivers {usp_en}. "
                    f"{offer_en} with {ship_en}."
                ),
                "description": f"{name} — {usp_en}. {ship_en}.",
                "cta": "Shop Now",
            },
            "transformation": {
                "hook": f"See how {name} elevates your day",
                "headline": f"Better daily routine: {name}" if platform != "google_search" else f"Experience {name}",
                "primary_text": (
                    f"Step up your routine with {name} from {bname}. Thoughtfully crafted for "
                    f"{usp_en}. {guar_en}."
                ),
                "description": f"Elevate your routine with {name} by {bname}. {offer_en}.",
                "cta": "Learn More",
            },
            "social-proof": {
                "hook": f"Why shoppers keep choosing {name}",
                "headline": f"Customer favorite: {name}" if platform != "google_search" else f"Top-Rated {name}",
                "primary_text": (
                    f"{proof_en}. Discover why {name} from {bname} stands out with {usp_en}. "
                    f"Backed by {guar_en}."
                ),
                "description": f"{proof_en}. Order {name} today with {ship_en}.",
                "cta": "Shop Now",
            },
            "urgency": {
                "hook": f"{offer_en} on {name}",
                "headline": f"Limited offer: {name}" if platform != "google_search" else f"{name} Launch Offer",
                "primary_text": (
                    f"Act now: {offer_en} on {name} by {bname}. Enjoy {ship_en} and {guar_en} "
                    "while stock lasts."
                ),
                "description": f"{offer_en} on {name}. {ship_en} and {guar_en}.",
                "cta": "Claim Offer",
            },
        }
        chosen = templates.get(angle, templates["pain-point"])

        headlines_rsa = [
            f"{name} Official Store",
            f"Shop {name} Online",
            f"{offer_en} {name}",
            f"{name} by {bname}",
        ]
        descriptions_rsa = [
            f"Discover {name} by {bname}. Built for {usp_en} with {ship_en}.",
            f"{offer_en} on {name}. {proof_en} and {guar_en}.",
        ]
        keywords = [name.lower(), f"buy {name.lower()}", f"{name.lower()} online", f"best {name.lower()}"]
        hashtags = [f"#{slugify(name).replace('-', '')}", "#ShopOnline", f"#{slugify(bname).replace('-', '')}"]
        display_paths = ["shop", slugify(angle)[:15]]
        beats = (
            [
                f"[0-3s] Scroll-stopping hook: {chosen['hook']}",
                f"[3-8s] Relatable problem setup and reveal of {name}",
                f"[8-15s] Live demo highlighting key benefit: {usp_en}",
                f"[15-20s] Clear CTA: {chosen['cta']} ({offer_en})",
            ]
            if PLATFORM_SPECS.get(platform, {}).get("vertical")
            else []
        )

    # Fold-aware tightening for Meta Feed & concise punchy formatting for X
    primary_text = chosen["primary_text"]
    if platform == "meta_feed" and len(primary_text) > 125:
        primary_text = smart_truncate(primary_text, 125)
    elif platform == "x":
        tag_str = " ".join(hashtags[:2])
        combined = f"{chosen['hook']} — {chosen['description']} {tag_str}"
        primary_text = smart_truncate(combined, limits.get("primary_text", 280))

    hook_clean = _safe_text(chosen["hook"], banned, limits.get("hook", 60))
    headline_clean = _safe_text(chosen["headline"], banned, limits.get("headline", 40), no_excl=no_excl)
    primary_clean = _safe_text(primary_text, banned, limits.get("primary_text", 220))
    desc_clean = _safe_text(chosen["description"], banned, limits.get("description", 90))
    cta_clean = _safe_text(chosen["cta"], banned) or ("اطلب الآن" if lang == "ar" else "Shop Now")

    if not headline_clean:
        headline_clean = smart_truncate(name, limits.get("headline", 30))
    if not desc_clean:
        desc_clean = smart_truncate(cta_clean, limits.get("description", 90))

    hl_limit = limits.get("headline", 30)
    desc_limit = limits.get("description", 90)
    clean_headlines = (
        [
            h
            for h in (_safe_text(x, banned, hl_limit, no_excl=no_excl) for x in headlines_rsa)
            if h
        ]
        if platform == "google_search"
        else []
    )
    clean_descriptions = (
        [
            d
            for d in (_safe_text(x, banned, desc_limit) for x in descriptions_rsa)
            if d
        ]
        if platform == "google_search"
        else []
    )

    return {
        "hook": "" if platform == "google_search" else hook_clean,
        "headline": headline_clean,
        "primary_text": primary_clean,
        "description": desc_clean,
        "cta": cta_clean,
        "headlines": clean_headlines,
        "descriptions": clean_descriptions,
        "keywords": keywords if platform == "google_search" else [],
        "hashtags": (hashtags[:2] if platform == "x" else hashtags)
        if platform in ("meta_reels", "tiktok", "snapchat", "x")
        else [],
        "display_paths": [smart_truncate(p, 15) for p in display_paths] if platform == "google_search" else [],
        "beats": beats,
        "funnel_stage": strat_angle.get("funnel_stage") or _ANGLE_FUNNEL.get(angle, "TOF"),
    }


def _variant(
    brand: BrandKit,
    product: ProductBrief,
    platform: str,
    lang: str,
    idx: int,
    *,
    angle_idx: int,
    strategy: dict[str, Any] | None = None,
    llm: Any = None,
) -> AdVariant:
    angle = ANGLE_CYCLE[angle_idx % len(ANGLE_CYCLE)]
    banned = BANNED_CLAIMS + list(brand.forbidden_claims or [])
    copy = _extract_angle_copy(brand, product, platform, lang, angle, strategy, banned)

    # Optional live LLM enrichment
    if llm is not None and getattr(llm, "name", "mock") != "mock" and hasattr(llm, "complete_structured"):
        limits = LIMITS.get(platform, {})
        no_excl = bool(PLATFORM_SPECS.get(platform, {}).get("no_exclamation_in_headline", False))
        prompt = (
            f"Write a {platform} ad variant in language='{lang}' using angle='{angle}'.\n"
            f"Brand: {_brand_display_name(brand, lang)} | Tone: {brand.tone}\n"
            f"Product: {product.product_name} | Offer: {product.offer}\n"
            f"Limits: {limits}. Forbidden claims: {brand.forbidden_claims}.\n"
            + ("Google Search headlines MUST NOT contain '!'. Include 3-4 headlines and 2 descriptions." if no_excl else "")
        )
        fallback_obj = _LLMCreativeCopy(
            hook=copy["hook"],
            headline=copy["headline"],
            primary_text=copy["primary_text"],
            description=copy["description"],
            cta=copy["cta"],
            headlines=copy["headlines"],
            descriptions=copy["descriptions"],
            keywords=copy["keywords"],
            hashtags=copy["hashtags"],
        )
        try:
            enriched, _usage = llm.complete_structured(
                prompt,
                _LLMCreativeCopy,
                system="You are a bilingual direct-response performance copywriter.",
                fallback_fn=lambda: fallback_obj,
                max_repair_attempts=1,
            )
            if enriched.headline.strip():
                copy["headline"] = _safe_text(enriched.headline, banned, limits.get("headline", 40), no_excl=no_excl)
            if enriched.primary_text.strip():
                copy["primary_text"] = _safe_text(enriched.primary_text, banned, limits.get("primary_text", 220))
            if enriched.description.strip():
                copy["description"] = _safe_text(enriched.description, banned, limits.get("description", 90))
            if enriched.hook.strip() and platform != "google_search":
                copy["hook"] = _safe_text(enriched.hook, banned, limits.get("hook", 60))
            if enriched.cta.strip():
                copy["cta"] = _safe_text(enriched.cta, banned) or copy["cta"]
            if platform == "google_search" and enriched.headlines:
                copy["headlines"] = [
                    h
                    for h in (_safe_text(x, banned, limits.get("headline", 30), no_excl=True) for x in enriched.headlines[:15])
                    if h
                ] or copy["headlines"]
            if platform == "google_search" and enriched.descriptions:
                copy["descriptions"] = [
                    d
                    for d in (_safe_text(x, banned, limits.get("description", 90)) for x in enriched.descriptions[:4])
                    if d
                ] or copy["descriptions"]
        except Exception:
            pass

    personas = (strategy or {}).get("personas") or []
    persona_name = ""
    if personas:
        p_obj = personas[angle_idx % len(personas)]
        persona_name = p_obj.get("name", "") if isinstance(p_obj, dict) else getattr(p_obj, "name", "")

    source = platform.split("_")[0]
    medium = str(PLATFORM_SPECS.get(platform, {}).get("utm_medium", "paid_social"))
    term = copy["keywords"][0] if (platform == "google_search" and copy["keywords"]) else ""

    utm_url = build_utm_url(
        product.landing_page_url,
        source,
        medium=medium,
        campaign=slugify(product.product_name),
        content=f"{platform}-{lang}-{angle}-{idx + 1}",
        term=term,
    )

    funnel_stage = copy["funnel_stage"]
    if funnel_stage not in ("TOF", "MOF", "BOF"):
        funnel_stage = "TOF"

    return AdVariant(
        variant_id=f"{platform}-{lang}-{idx + 1}",
        platform=platform,  # type: ignore[arg-type]
        language=lang,  # type: ignore[arg-type]
        angle=angle,
        hook=copy["hook"],
        headline=copy["headline"],
        primary_text=copy["primary_text"],
        description=copy["description"],
        cta=copy["cta"],
        utm_url=utm_url,
        media_prompt=_media_prompt(brand, product, platform, lang, angle),
        video_storyboard_beats=copy["beats"],
        funnel_stage=funnel_stage,  # type: ignore[arg-type]
        persona=persona_name,
        headlines=copy["headlines"],
        descriptions=copy["descriptions"],
        keywords=copy["keywords"],
        hashtags=copy["hashtags"],
        display_paths=copy["display_paths"],
    )


def generate_variants(
    brand: BrandKit,
    product: ProductBrief,
    platforms: list[str] | None = None,
    strategy: dict[str, Any] | None = None,
    llm: Any = None,
    variants_per_platform: int = 1,
) -> list[AdVariant]:
    """Generate strategy-aware, platform-native variants across chosen platforms and languages."""
    if platforms is None:
        chosen = list(DEFAULT_PLATFORMS)
    else:
        chosen = [p for p in platforms if p in PLATFORMS] or list(DEFAULT_PLATFORMS)

    langs = ["en", "ar"] if brand.languages == "bilingual" else [brand.languages]
    count_per = max(1, int(variants_per_platform or 1))
    variants: list[AdVariant] = []
    idx = 0
    for platform in chosen:
        for lang in langs:
            for rep in range(count_per):
                variants.append(
                    _variant(
                        brand,
                        product,
                        platform,
                        lang,
                        idx,
                        angle_idx=idx + rep,
                        strategy=strategy,
                        llm=llm,
                    )
                )
                idx += 1
    return variants
