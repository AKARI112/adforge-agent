"""Creative agent: platform-native ad variants + media prompt packs."""
from __future__ import annotations

from generators.utm_builder import build_utm_url, slugify
from models.schemas import AdVariant, BrandKit, ProductBrief

PLATFORMS = ["meta_feed", "meta_reels", "tiktok", "snapchat", "google_search"]
ANGLE_CYCLE = ["pain-point", "transformation", "social-proof", "urgency"]


def _media_prompt(product: ProductBrief, platform: str, lang: str) -> dict:
    vertical = platform in ("meta_reels", "tiktok", "snapchat")
    return {
        "image_prompt": {
            "subject": product.product_name, "camera": "close-up, eye-level",
            "lighting": "soft natural daylight", "mood": "premium, clean, trustworthy",
            "aspect_ratio": "9:16" if vertical else "1:1",
            "prompt": (f"Premium product photo of {product.product_name}, close-up, "
                       "soft natural daylight, clean background, trustworthy mood"),
        },
        "video_prompt": {
            "subject": product.product_name, "camera": "handheld UGC style, quick cuts",
            "lighting": "bright indoor daylight", "mood": "energetic and authentic",
            "aspect_ratio": "9:16", "duration_seconds": 20,
            "prompt": (f"20s vertical UGC video showing {product.product_name} in use, "
                       "hook in first 3 seconds, captions on screen"),
        },
        "language": lang,
    }


def _variant(brand, product, platform, lang, idx) -> AdVariant:
    angle = ANGLE_CYCLE[idx % len(ANGLE_CYCLE)]
    name, offer = product.product_name, product.offer
    if lang == "ar":
        hook = f"لسّا تعاني؟ جرّب {name}"[:60]
        headline = f"{name}"[:30] if platform == "google_search" else f"اكتشف {name}"
        primary = f"{hook}. {offer or 'جودة تثق فيها'} من {brand.brand_name}."
        desc = (offer or "اطلب الآن")[:90]
        cta = "اطلب الآن"
        beats = ["هوك في أول 3 ثوانٍ", "عرض المنتج أثناء الاستخدام",
                 "النتيجة والفائدة", "دعوة للطلب الآن"]
    else:
        hook = f"Still struggling? Try {name}"[:60]
        headline = f"{name}"[:30] if platform == "google_search" else f"Discover {name}"
        primary = f"{hook}. {offer or 'Quality you can trust'} from {brand.brand_name}."
        desc = (offer or "Shop now")[:90]
        cta = "Shop Now"
        beats = ["Hook in first 3 seconds", "Show product in use",
                 "Result and benefit", "Call to action"]
    source = platform.split("_")[0]
    return AdVariant(
        variant_id=f"{platform}-{lang}-{idx + 1}", platform=platform, language=lang,
        angle=angle, hook=hook, headline=headline, primary_text=primary,
        description=desc, cta=cta,
        utm_url=build_utm_url(product.landing_page_url, source,
                              campaign=slugify(name), content=f"{platform}-{lang}-{angle}"),
        media_prompt=_media_prompt(product, platform, lang),
        video_storyboard_beats=beats,
    )


def generate_variants(brand: BrandKit, product: ProductBrief,
                      platforms: list[str] | None = None) -> list[AdVariant]:
    chosen = [p for p in (platforms or PLATFORMS) if p in PLATFORMS] or PLATFORMS
    langs = ["en", "ar"] if brand.languages == "bilingual" else [brand.languages]
    variants, idx = [], 0
    for platform in chosen:
        for lang in langs:
            variants.append(_variant(brand, product, platform, lang, idx))
            idx += 1
    return variants
