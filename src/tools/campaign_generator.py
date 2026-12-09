"""campaign_generator tool: bilingual (Arabic + English) campaign assets."""
from __future__ import annotations

from tools.brand_memory import BrandProfile


def _scrub(text: str, forbidden: list[str]) -> str:
    for word in forbidden:
        if word:
            text = text.replace(word, "").replace(word.capitalize(), "")
    return " ".join(text.split())


def generate_campaign(analysis: dict, brand: BrandProfile | None = None) -> dict:
    """Generate SEO descriptions, Meta/TikTok ads and video scripts.

    ``analysis`` is the dict returned by :func:`tools.product_analyzer.analyze_product`.
    Output is tailored to the saved brand profile (tone, audience, forbidden words).
    """
    brand = brand or BrandProfile(brand_name="Your Brand")
    name = analysis["product_name"]
    category = analysis.get("category", "general e-commerce")
    usps = analysis.get("usp", [])
    pains = analysis.get("customer_pain_points", [])
    tiers = analysis.get("pricing_tiers", [])
    price = tiers[0]["price"] if tiers else 49.0
    forbidden = brand.forbidden_words
    usp_en = "; ".join(usps[:3])
    pain_en = pains[0] if pains else "products that underdeliver"

    en_description = _scrub(
        f"Discover {name} by {brand.brand_name} — the {category} essential "
        f"made for {brand.target_audience}. Tired of {pain_en.lower()}? "
        f"{name} delivers: {usp_en}. Order today for ${price:.2f} with fast "
        f"shipping and an easy returns policy. Tone: {brand.tone}.",
        forbidden,
    )
    ar_description = _scrub(
        f"اكتشف {name} من {brand.brand_name} — الخيار الأمثل في مجال {category} "
        f"والمصمم خصيصًا لـ{brand.target_audience}. ودّع المشاكل اليومية واستمتع "
        f"بجودة موثوقة وسهولة استخدام كل يوم. اطلب الآن بسعر {price:.2f} دولار "
        f"مع شحن سريع وإمكانية استرجاع سهلة.",
        forbidden,
    )

    def ad(platform: str, hook_en: str, hook_ar: str, cta_en: str, cta_ar: str) -> dict:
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
            "cta_en": cta_en,
            "cta_ar": cta_ar,
        }

    ads = [
        ad(
            "meta",
            f"Still struggling with {pain_en.lower()}?",
            "لسّا تعاني من نفس المشكلة كل يوم؟",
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
            "hook_en": f"Stop scrolling — if you hate {pain_en.lower()}, watch this.",
            "hook_ar": "وقف التمرير — إذا تعبت من نفس المشكلة، شوف هذا الفيديو.",
            "script_en": (
                f"[0-3s] Hook to camera. [3-12s] Show the problem. "
                f"[12-24s] Demo {name} and its top benefit: {usps[0] if usps else 'quality'}. "
                f"[24-30s] CTA: link in bio, bundle offer ends soon."
            ),
            "script_ar": (
                f"[0-3ث] خطاف مباشر للكاميرا. [3-12ث] اعرض المشكلة. "
                f"[12-24ث] جرّب {name} واعرض أهم ميزة. "
                f"[24-30ث] دعوة للإجراء: الرابط في البايو والعرض محدود."
            ),
            "visual_style": brand.visual_style,
        },
        {
            "format": "testimonial (20s)",
            "hook_en": "I was skeptical… then I tried it for 7 days.",
            "hook_ar": "كنت متردد… وبعدين جرّبته لمدة ٧ أيام.",
            "script_en": (
                "[0-5s] Honest first impression. [5-15s] Day-by-day results. "
                "[15-20s] Verdict + where to buy."
            ),
            "script_ar": (
                "[0-5ث] انطباع أول صريح. [5-15ث] النتائج يومًا بعد يوم. "
                "[15-20ث] الخلاصة ومن أين تشتري."
            ),
            "visual_style": brand.visual_style,
        },
    ]

    return {
        "product_name": name,
        "brand_name": brand.brand_name,
        "tone": brand.tone,
        "target_audience": brand.target_audience,
        "seo": {
            "title_en": _scrub(f"{name} | {brand.brand_name} — Official Store", forbidden),
            "title_ar": _scrub(f"{name} | {brand.brand_name} — المتجر الرسمي", forbidden),
            "description_en": en_description,
            "description_ar": ar_description,
            "keywords_en": [name.lower(), category, "buy online", brand.brand_name.lower()],
            "keywords_ar": [name, "شراء أونلاين", brand.brand_name],
        },
        "ads": ads,
        "video_scripts": video_scripts,
    }
