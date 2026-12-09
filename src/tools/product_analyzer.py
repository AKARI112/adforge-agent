"""product_analyzer tool: structured bilingual positioning from raw product specs/ideas.

Deterministic word-boundary heuristics so it works fully offline (mock mode).
When a live LLM provider is configured, the agent/strategist layer can enrich these results.
"""
from __future__ import annotations

import re
from typing import Any

from agents.compliance import normalize_arabic

_CATEGORY_HINTS: dict[str, list[str]] = {
    "beauty & skincare": [
        "serum", "skincare", "skin", "cream", "moisturizer", "cleanser", "retinol",
        "sunscreen", "cosmetic", "beauty", "spf", "بشرة", "سيروم", "كريم", "ترطيب", "تجميل", "عناية",
    ],
    "fragrance & perfume": [
        "perfume", "fragrance", "oud", "musk", "cologne", "scent", "parfum",
        "عطر", "عود", "مسك", "بخور", "عطور",
    ],
    "home & kitchen": [
        "kitchen", "lamp", "organizer", "home", "cookware", "blender", "coffee",
        "furniture", "decor", "مطبخ", "منزل", "منظم", "ديكور", "قهوة", "أثاث",
    ],
    "fitness & health": [
        "fitness", "yoga", "protein", "health", "supplement", "workout", "gym",
        "wellness", "vitamin", "رياضة", "صحة", "بروتين", "فيتامين", "لياقة", "تمرين",
    ],
    "fashion": [
        "bag", "shoes", "watch", "fashion", "abaya", "dress", "jacket", "apparel",
        "jewelry", "sneaker", "حقيبة", "حذاء", "ساعة", "أزياء", "عباية", "ملابس", "مجوهرات",
    ],
    "electronics": [
        "charger", "wireless", "smart", "usb", "earbuds", "headphones", "powerbank",
        "laptop", "gadget", "keyboard", "شاحن", "ذكي", "سماعة", "لاسلكي", "إلكترونيات",
    ],
    "pet supplies": [
        "pet", "cat", "dog", "collar", "kibble", "litter", "grooming",
        "قط", "قطط", "كلب", "كلاب", "حيوانات أليفة",
    ],
    "food & beverage": [
        "organic", "honey", "dates", "tea", "snack", "chocolate", "spices", "beverage",
        "عسل", "تمور", "شاي", "مأكولات", "مشروبات", "شوكولاتة", "عضوي",
    ],
    "saas & software": [
        "saas", "software", "platform", "crm", "erp", "dashboard", "api", "analytics",
        "automation", "cloud", "app", "workflow", "برمجيات", "منصة", "تطبيق", "أتمتة", "سحابي",
    ],
    "baby & parenting": [
        "baby", "stroller", "diaper", "infant", "toddler", "maternity", "nursery",
        "أطفال", "رضيع", "حامل", "أمومة", "عربة أطفال",
    ],
    "automotive & travel": [
        "car", "automotive", "luggage", "suitcase", "travel", "dashcam", "backpack",
        "سيارة", "سفر", "شنطة سفر", "سيارات",
    ],
    "education & courses": [
        "course", "bootcamp", "academy", "training", "coaching", "ebook", "workshop",
        "دورة", "أكاديمية", "تدريب", "تعليم", "كورس",
    ],
}

_CATEGORY_AR: dict[str, str] = {
    "beauty & skincare": "العناية بالبشرة والجمال",
    "fragrance & perfume": "العطور والعود",
    "home & kitchen": "المنزل والمطبخ",
    "fitness & health": "اللياقة والصحة",
    "fashion": "الأزياء والإكسسوارات",
    "electronics": "الإلكترونيات والأجهزة الذكية",
    "pet supplies": "مستلزمات الحيوانات الأليفة",
    "food & beverage": "الأغذية والمشروبات",
    "saas & software": "البرمجيات والحلول السحابية",
    "baby & parenting": "مستلزمات الأم والطفل",
    "automotive & travel": "السيارات ومستلزمات السفر",
    "education & courses": "التعليم والدورات التدريبية",
    "general e-commerce": "التجارة الإلكترونية العامة",
}

_PAIN_POINTS: dict[str, list[str]] = {
    "beauty & skincare": [
        "Products that promise results but irritate sensitive skin",
        "Complicated multi-step routines that are hard to maintain",
    ],
    "fragrance & perfume": [
        "Fragrances that fade within an hour in warm climates",
        "Overpriced designer scents that smell generic",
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
    "food & beverage": [
        "Artificial ingredients and hidden sugars in everyday options",
        "Inconsistent freshness when ordering online",
    ],
    "saas & software": [
        "Manual repetitive workflows that slow down growing teams",
        "Disconnected tools with poor visibility into ROI",
    ],
    "baby & parenting": [
        "Uncertainty about material safety and skin gentleness",
        "Bulky baby gear that is difficult to carry daily",
    ],
    "automotive & travel": [
        "Unorganized gear and discomfort during long commutes or trips",
        "Low-durability travel accessories that fail mid-journey",
    ],
    "education & courses": [
        "Outdated theory with no practical, job-ready application",
        "Long unstructured lessons that are hard to finish",
    ],
}

_PAIN_POINTS_AR: dict[str, list[str]] = {
    "beauty & skincare": [
        "منتجات تسبب تحسس البشرة ولا تفي بوعودها",
        "روتين عناية معقد وطويل يصعب الالتزام به يوميًا",
    ],
    "fragrance & perfume": [
        "عطور يختفي ثباتها بسرعة في الأجواء الحارة",
        "أسعار مرتفعة لتركيبات مكررة لا تمنحك تميزًا",
    ],
    "home & kitchen": [
        "الفوضى اليومية وضياع الوقت في البحث عن الأدوات",
        "منتجات ضعيفة الجودة تتلف بعد أسابيع قليلة",
    ],
    "fitness & health": [
        "ضيق الوقت وصعوبة الالتزام بجلسات النادي الطويلة",
        "منتجات عامة لا تناسب احتياجاتك اليومية",
    ],
    "fashion": [
        "تصاميم تفقد رونقها سريعًا بعد الغسيل أو الاستخدام",
        "القلق من عدم تطابق المقاس والجودة عند الشراء أونلاين",
    ],
    "electronics": [
        "نفاد البطارية والشحن البطيء في الأوقات الحرجة",
        "كثرة الأسلاك وعدم توافق الملحقات مع أجهزتك",
    ],
    "pet supplies": [
        "الفوضى والروائح والحاجة المستمرة للتنظيف في المنزل",
        "القلق من مكونات غير آمنة على صحة الحيوان الأليف",
    ],
    "food & beverage": [
        "الإضافات الصناعية والسكريات المخفية في المنتجات المعتادة",
        "عدم ضمان الطزاجة والجودة عند الطلب عبر الإنترنت",
    ],
    "saas & software": [
        "المهام اليدوية المتكررة التي تبطئ نمو الفريق",
        "تشتت الأدوات وصعوبة قياس العائد الحقيقي",
    ],
    "baby & parenting": [
        "القلق من أمان الخامات على بشرة الطفل الحساسة",
        "مستلزمات ثقيلة وصعبة الاستخدام أثناء التنقل اليومي",
    ],
    "automotive & travel": [
        "عدم التنظيم وانخفاض الراحة أثناء القيادة والسفر الطويل",
        "مستلزمات سفر سريعة التلف لا تتحمل الاستخدام المتكرر",
    ],
    "education & courses": [
        "محتوى نظري مكرر دون تطبيق عملي حقيقي",
        "دورات طويلة غير منظمة يصعب إكمالها",
    ],
}

_DEFAULT_PAIN = [
    "Paying premium prices for products that underdeliver",
    "Lack of trustworthy reviews and clear product information",
]

_DEFAULT_PAIN_AR = [
    "دفع أسعار مرتفعة مقابل منتجات لا تحقق القيمة المتوقعة",
    "غياب المعلومات الواضحة والتجارب الموثوقة قبل الشراء",
]


def _word_hit(normalized_text: str, hint: str) -> bool:
    norm_hint = normalize_arabic(hint).lower()
    if not norm_hint:
        return False
    escaped = re.escape(norm_hint).replace(r"\ ", r"\s+")
    return bool(re.search(rf"(?<!\w){escaped}(?!\w)", normalized_text, re.UNICODE))


def _detect_category(text: str) -> str:
    normalized = normalize_arabic(text).lower()
    best, best_hits = "general e-commerce", 0
    for category, hints in _CATEGORY_HINTS.items():
        hits = sum(1 for h in hints if _word_hit(normalized, h))
        if hits > best_hits:
            best, best_hits = category, hits
    return best


def _features(description: str, features: list[str] | None) -> list[str]:
    if features:
        return [f.strip() for f in features if str(f).strip()]
    parts = re.split(r"[.;\n•،]|(?:\s+[-–—]\s+)", description or "")
    cleaned = [p.strip() for p in parts if len(p.strip()) > 10]
    return cleaned[:5] or ([description.strip()] if (description or "").strip() else [])


def analyze_product(
    product_name: str,
    description: str = "",
    price: float | None = None,
    features: list[str] | None = None,
    target_audience: str = "",
    currency: str = "USD",
    category: str = "",
) -> dict[str, Any]:
    """Return structured bilingual positioning, USPs, pricing tiers, and pain points."""
    if not product_name or not product_name.strip():
        raise ValueError("product_name is required")
    clean_name = product_name.strip()
    feats = _features(description, features)
    detected_category = (
        category.strip().lower()
        if category and category.strip()
        else _detect_category(f"{clean_name} {description}")
    )
    category_ar = _CATEGORY_AR.get(detected_category, _CATEGORY_AR["general e-commerce"])
    base = float(price) if price is not None else 49.0
    if base < 0:
        raise ValueError("price must be non-negative")
    curr = (currency or "USD").strip().upper()
    audience = target_audience.strip() or "value-conscious online shoppers"

    pains_en = list(_PAIN_POINTS.get(detected_category, _DEFAULT_PAIN))
    pains_ar = list(_PAIN_POINTS_AR.get(detected_category, _DEFAULT_PAIN_AR))

    return {
        "product_name": clean_name,
        "category": detected_category,
        "category_ar": category_ar,
        "price": round(base, 2),
        "currency": curr,
        "positioning": (
            f"{clean_name} is positioned as a premium yet accessible "
            f"{detected_category} solution for {audience}, competing on proven quality "
            f"and everyday convenience rather than price alone."
        ),
        "positioning_ar": (
            f"يتموضع {clean_name} كخيار موثوق وعالي الجودة في فئة {category_ar} "
            f"مصمم خصيصًا لـ {audience} بتركيز على الأداء الفعلي وسهولة الاستخدام اليومي."
        ),
        "usp": [
            f"Designed specifically for {audience}",
            *[f"Key benefit: {f}" for f in feats[:3]],
            "Backed by clear usage guidance in Arabic and English",
        ],
        "features": feats,
        "customer_pain_points": pains_en,
        "customer_pain_points_ar": pains_ar,
        "pricing_tiers": [
            {"tier": "Starter", "price": round(base, 2), "currency": curr, "includes": "1 unit"},
            {
                "tier": "Most Popular",
                "price": round(base * 1.8, 2),
                "currency": curr,
                "includes": "2 units (save 10%)",
            },
            {
                "tier": "Best Value",
                "price": round(base * 2.4, 2),
                "currency": curr,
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
