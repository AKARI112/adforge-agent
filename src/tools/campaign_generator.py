"""campaign_generator tool: clean bilingual (Arabic + English) campaign assets."""
from __future__ import annotations

from typing import Any

from agents.compliance import BANNED_CLAIMS, scrub_prohibited
from tools.brand_memory import BrandProfile

_CURRENCY_AR: dict[str, str] = {
    "USD": "دولار",
    "SAR": "ريال سعودي",
    "AED": "درهم إماراتي",
    "KWD": "دينار كويتي",
    "QAR": "ريال قطري",
    "BHD": "دينار بحريني",
    "OMR": "ريال عماني",
    "EGP": "جنيه مصري",
    "JOD": "دينار أردني",
    "EUR": "يورو",
    "GBP": "جنيه إسترليني",
}

_CURRENCY_SYMBOL: dict[str, str] = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
}


def _scrub(text: str, forbidden: list[str]) -> str:
    return scrub_prohibited(text, forbidden)


def _format_price_en(price: float, currency: str) -> str:
    curr = (currency or "USD").strip().upper()
    sym = _CURRENCY_SYMBOL.get(curr)
    if sym:
        return f"{sym}{price:.2f}"
    return f"{price:.2f} {curr}"


def _format_price_ar(price: float, currency: str) -> str:
    curr = (currency or "USD").strip().upper()
    label = _CURRENCY_AR.get(curr, curr)
    return f"{price:.2f} {label}"


def generate_campaign(analysis: dict[str, Any], brand: BrandProfile | None = None) -> dict[str, Any]:
    """Generate clean bilingual SEO descriptions, Meta/TikTok ads, and video scripts.

    ``analysis`` is the dict returned by :func:`tools.product_analyzer.analyze_product`.
    Output is tailored to the saved brand profile and scrubbed against all prohibited claims.
    """
    brand = brand or BrandProfile(brand_name="Your Brand")
    name = analysis["product_name"]
    category = analysis.get("category", "general e-commerce")
    category_ar = analysis.get("category_ar") or category
    currency = (analysis.get("currency") or "USD").strip().upper()
    usps = analysis.get("usp", [])
    pains = analysis.get("customer_pain_points", [])
    pains_ar = analysis.get("customer_pain_points_ar", [])
    tiers = analysis.get("pricing_tiers", [])
    price = float(tiers[0]["price"]) if tiers else 49.0

    forbidden = list(BANNED_CLAIMS) + list(brand.forbidden_words or [])
    usp_en = "; ".join(usps[:3]) if usps else "everyday quality you can count on"
    pain_en = pains[0] if pains else "products that underdeliver"
    pain_ar = pains_ar[0] if pains_ar else "المشاكل اليومية المعتادة"

    price_en = _format_price_en(price, currency)
    price_ar = _format_price_ar(price, currency)

    en_description = _scrub(
        f"Discover {name} by {brand.brand_name} — the {category} essential "
        f"made for {brand.target_audience}. Tired of {pain_en.lower()}? "
        f"{name} delivers: {usp_en}. Order today for {price_en} with fast "
        f"shipping and an easy returns policy.",
        forbidden,
    )
    ar_description = _scrub(
        f"اكتشف {name} من {brand.brand_name} — الخيار الأمثل في مجال {category_ar} "
        f"والمصمم خصيصًا لـ{brand.target_audience}. ودّع {pain_ar} واستمتع "
        f"بجودة موثوقة وسهولة استخدام كل يوم. اطلب الآن بسعر {price_ar} "
        f"مع شحن سريع وإمكانية استرجاع سهلة.",
        forbidden,
    )

    def ad(platform: str, hook_en: str, hook_ar: str, cta_en: str, cta_ar: str) -> dict[str, str]:
        return {
            "platform": platform,
            "hook_en": _scrub(hook_en, forbidden),
            "hook_ar": _scrub(hook_ar, forbidden),
            "primary_text_en": _scrub(
                f"{hook_en} {name} by {brand.brand_name} is built for "
                f"{brand.target_audience}. {usp_en}.",
                forbidden,
            ),
            "primary_text_ar": _scrub(
                f"{hook_ar} {name} من {brand.brand_name} مصمم خصيصًا لك، "
                f"بجودة عالية وتجربة استخدام سهلة كل يوم.",
                forbidden,
            ),
            "cta_en": _scrub(cta_en, forbidden) or "Shop Now",
            "cta_ar": _scrub(cta_ar, forbidden) or "تسوق الآن",
        }

    ads = [
        ad(
            "meta",
            f"Still struggling with {pain_en.lower()}?",
            f"لسّا تعاني من {pain_ar}؟",
            "Shop Now",
            "تسوق الآن",
        ),
        ad(
            "meta",
            f"Meet {name}: the upgrade your routine deserves.",
            f"تعرّف على {name}: الترقية التي تستحقها يومياتك.",
            "Learn More",
            "اعرف المزيد",
        ),
        ad(
            "tiktok",
            "POV: you finally found the one product that actually works.",
            "أخيرًا لقيت المنتج اللي يشتغل فعلًا!",
            "Tap to shop",
            "اضغط للتسوق",
        ),
        ad(
            "tiktok",
            "3 reasons everyone is switching to this — watch till the end.",
            "٣ أسباب تخلي الكل يتحول لهذا المنتج — كمّل للنهاية.",
            "Get yours today",
            "اطلب نسختك اليوم",
        ),
    ]

    video_scripts = [
        {
            "format": "short-form (30s)",
            "hook_en": _scrub(f"Stop scrolling — if you hate {pain_en.lower()}, watch this.", forbidden),
            "hook_ar": _scrub(f"وقف التمرير — إذا تعبت من {pain_ar}، شوف هذا الفيديو.", forbidden),
            "script_en": _scrub(
                f"[0-3s] Hook to camera. [3-12s] Show the problem. "
                f"[12-24s] Demo {name} and its top benefit: {usps[0] if usps else 'quality'}. "
                f"[24-30s] CTA: link in bio, bundle offer ends soon.",
                forbidden,
            ),
            "script_ar": _scrub(
                f"[0-3ث] خطاف مباشر للكاميرا. [3-12ث] اعرض المشكلة. "
                f"[12-24ث] جرّب {name} واعرض أهم ميزة. "
                f"[24-30ث] دعوة للإجراء: الرابط في البايو والعرض محدود.",
                forbidden,
            ),
            "visual_style": brand.visual_style,
        },
        {
            "format": "testimonial (20s)",
            "hook_en": _scrub("I was skeptical… then I tried it for 7 days.", forbidden),
            "hook_ar": _scrub("كنت متردد… وبعدين جرّبته لمدة ٧ أيام.", forbidden),
            "script_en": _scrub(
                "[0-5s] Honest first impression. [5-15s] Day-by-day results. "
                "[15-20s] Verdict + where to buy.",
                forbidden,
            ),
            "script_ar": _scrub(
                "[0-5ث] انطباع أول صريح. [5-15ث] النتائج يومًا بعد يوم. "
                "[15-20ث] الخلاصة ومن أين تشتري.",
                forbidden,
            ),
            "visual_style": brand.visual_style,
        },
    ]

    keywords_en = [k for k in (_scrub(x, forbidden) for x in [name.lower(), category, "buy online", brand.brand_name.lower()]) if k]
    keywords_ar = [k for k in (_scrub(x, forbidden) for x in [name, category_ar, "شراء أونلاين", brand.brand_name]) if k]

    return {
        "product_name": name,
        "brand_name": brand.brand_name,
        "currency": currency,
        "tone": brand.tone,
        "target_audience": brand.target_audience,
        "seo": {
            "title_en": _scrub(f"{name} | {brand.brand_name} — Official Store", forbidden),
            "title_ar": _scrub(f"{name} | {brand.brand_name} — المتجر الرسمي", forbidden),
            "description_en": en_description,
            "description_ar": ar_description,
            "keywords_en": keywords_en,
            "keywords_ar": keywords_ar,
        },
        "ads": ads,
        "video_scripts": video_scripts,
    }
