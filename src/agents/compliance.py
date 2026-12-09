"""Platform compliance, Arabic normalization, and policy/editorial rules engine."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# Platform character & format specifications across all 6 supported platforms.
PLATFORM_SPECS: dict[str, dict[str, Any]] = {
    "google_search": {
        "limits": {"headline": 30, "description": 90},
        "max_headlines": 15,
        "max_descriptions": 4,
        "display_path_limit": 15,
        "no_exclamation_in_headline": True,
        "vertical": False,
        "utm_medium": "cpc",
    },
    "meta_feed": {
        "limits": {"hook": 60, "headline": 40, "primary_text": 220, "description": 90},
        "fold_limit": 125,
        "vertical": False,
        "utm_medium": "paid_social",
    },
    "meta_reels": {
        "limits": {"hook": 60, "headline": 40, "primary_text": 220, "description": 90},
        "vertical": True,
        "utm_medium": "paid_social",
    },
    "tiktok": {
        "limits": {"hook": 60, "headline": 50, "primary_text": 100, "description": 90},
        "vertical": True,
        "utm_medium": "paid_social",
    },
    "snapchat": {
        "limits": {"hook": 60, "headline": 34, "primary_text": 220, "description": 90},
        "vertical": True,
        "utm_medium": "paid_social",
    },
    "x": {
        "limits": {"hook": 60, "headline": 70, "primary_text": 280, "description": 200},
        "vertical": False,
        "utm_medium": "paid_social",
    },
}

LIMITS: dict[str, dict[str, int]] = {
    platform: dict(spec["limits"]) for platform, spec in PLATFORM_SPECS.items()
}

# Core + MENA/GCC (SFDA / MoC) + Meta/Google prohibited advertising claims.
BANNED_CLAIMS: list[str] = [
    # Original baseline claims
    "guaranteed results",
    "100% effective",
    "miracle",
    "cure",
    "click here!!!",
    "you won't believe",
    "نتائج مضمونة",
    "فعّال 100%",
    "معجزة",
    "يعالج",
    "يشفي",
    # Extended Meta/Google & MENA/GCC SFDA medical / exaggerated claims
    "cures",
    "cured",
    "miraculous",
    "100% guaranteed",
    "instant weight loss",
    "get rich quick",
    "fda approved",
    "no side effects",
    "permanent cure",
    "مضمون 100%",
    "علاج فوري",
    "علاج نهائي",
    "شفاء تام",
    "تخسيس فوري",
    "بدون أعراض جانبية",
    "بدون أي أعراض جانبية",
    "مرخص طبيًا",
    "معتمد من هيئة الغذاء والدواء",
]

_ARABIC_DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_ARABIC_DIGITS_TABLE = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ARABIC_CHAR_TABLE = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ى": "ي",
        "ة": "ه",
        "ؤ": "و",
        "ئ": "ي",
        "٪": "%",
    }
)
_ARABIC_LETTER_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_EXCESSIVE_PUNCT_RE = re.compile(r"[!?]{3,}")
_ALL_CAPS_WORD_RE = re.compile(r"\b[A-Z]{4,}\b")
_UNSAFE_URL_SCHEME_RE = re.compile(r"^\s*(?:javascript|data|vbscript|file):", re.IGNORECASE)

_DIACRITIC_OPT = r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]*"
_ARABIC_EQUIV_GROUPS: dict[str, str] = {
    "ا": "[اأإآٱ]",
    "ي": "[يىئ]",
    "ه": "[هة]",
    "و": "[وؤ]",
    "%": "[%٪]",
}
_DIGIT_EQUIV: dict[str, str] = {
    "0": "[0٠۰]",
    "1": "[1١۱]",
    "2": "[2٢۲]",
    "3": "[3٣۳]",
    "4": "[4٤۴]",
    "5": "[5٥۵]",
    "6": "[6٦۶]",
    "7": "[7٧۷]",
    "8": "[8٨۸]",
    "9": "[9٩۹]",
}


def has_arabic(text: str) -> bool:
    return bool(_ARABIC_LETTER_RE.search(text or ""))


def normalize_arabic(text: str) -> str:
    """Normalize Arabic text for deterministic policy matching.

    Strips tashkeel/diacritics and tatweel, unifies alef/hamza/ya/ta-marbuta forms,
    converts Arabic-Indic digits to ASCII digits, and collapses whitespace.
    """
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = _ARABIC_DIACRITICS_RE.sub("", cleaned)
    cleaned = cleaned.translate(_ARABIC_CHAR_TABLE)
    cleaned = cleaned.translate(_ARABIC_DIGITS_TABLE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _normalize_for_matching(text: str) -> str:
    return normalize_arabic(text).lower()


def _is_word_char(ch: str) -> bool:
    if not ch:
        return False
    return ch.isalnum() or ch == "_"


def _build_normalized_phrase_pattern(norm_phrase: str) -> re.Pattern[str]:
    escaped = re.escape(norm_phrase)
    escaped = re.sub(r"\\ ", r"\\s+", escaped)
    prefix = r"(?<!\w)" if _is_word_char(norm_phrase[0]) else ""
    suffix = r"(?!\w)" if _is_word_char(norm_phrase[-1]) else ""
    return re.compile(f"{prefix}{escaped}{suffix}", re.IGNORECASE | re.UNICODE)


def contains_phrase(text: str, phrase: str) -> bool:
    """Unicode word-boundary + Arabic-normalized phrase check.

    Avoids false positives such as ``'cure'`` matching ``'secure'`` or ``'manicure'``
    while still catching Arabic variants with diacritics, tatweel, hamza, or ta-marbuta.
    """
    norm_text = _normalize_for_matching(text)
    norm_phrase = _normalize_for_matching(phrase)
    if not norm_text or not norm_phrase:
        return False
    pattern = _build_normalized_phrase_pattern(norm_phrase)
    return bool(pattern.search(norm_text))


def _build_fuzzy_original_pattern(phrase: str) -> re.Pattern[str] | None:
    """Build a regex matching ``phrase`` directly in raw un-normalized text."""
    norm = normalize_arabic(phrase)
    if not norm:
        return None
    parts: list[str] = []
    for ch in norm:
        if ch.isspace():
            parts.append(r"\s+")
        elif ch in _ARABIC_EQUIV_GROUPS:
            parts.append(_ARABIC_EQUIV_GROUPS[ch] + _DIACRITIC_OPT)
        elif ch in _DIGIT_EQUIV:
            parts.append(_DIGIT_EQUIV[ch])
        elif "\u0600" <= ch <= "\u06FF":
            parts.append(re.escape(ch) + _DIACRITIC_OPT)
        else:
            parts.append(re.escape(ch))
    body = "".join(parts)
    prefix = r"(?<!\w)" if _is_word_char(norm[0]) else ""
    suffix = r"(?!\w)" if _is_word_char(norm[-1]) else ""
    return re.compile(f"{prefix}{body}{suffix}", re.IGNORECASE | re.UNICODE)


def scrub_prohibited(text: str, phrases: list[str]) -> str:
    """Remove all prohibited phrases (EN & AR, diacritic/hamza-tolerant) cleanly."""
    if not text:
        return ""
    cleaned = text
    # Sort longest-first so multi-word phrases are scrubbed before single words.
    ordered = sorted({p.strip() for p in phrases if p and p.strip()}, key=len, reverse=True)
    for phrase in ordered:
        pattern = _build_fuzzy_original_pattern(phrase)
        if pattern is not None:
            cleaned = pattern.sub("", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?،؛؟])", r"\1", cleaned)
    cleaned = re.sub(r"([,.;:!?،؛؟]){2,}", r"\1", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    cleaned = cleaned.strip(" -–—,:;،؛")
    return cleaned


def smart_truncate(text: str, limit: int) -> str:
    """Truncate text to <= ``limit`` chars preferring clean word boundaries."""
    if limit <= 0:
        return ""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= limit:
        return cleaned
    candidate = cleaned[:limit]
    if limit < len(cleaned) and not cleaned[limit].isspace():
        last_space = candidate.rfind(" ")
        if last_space >= max(1, int(limit * 0.5)):
            candidate = candidate[:last_space]
    result = candidate.rstrip(" ,.;:-–—/،؛")
    if not result:
        result = cleaned[:limit].strip()
    return result


def check_editorial_issues(
    *,
    variant_id: str,
    platform: str,
    hook: str,
    headline: str,
    primary_text: str,
    description: str,
    headlines: list[str] | None = None,
    utm_url: str = "",
) -> list[dict[str, str]]:
    """Return structured editorial/platform compliance findings."""
    findings: list[dict[str, str]] = []
    spec = PLATFORM_SPECS.get(platform, {})

    if utm_url and _UNSAFE_URL_SCHEME_RE.match(utm_url):
        findings.append(
            {
                "severity": "blocker",
                "category": "security",
                "variant_id": variant_id,
                "field": "utm_url",
                "message": f"{variant_id}: unsafe URL scheme in utm_url",
                "suggestion": f"Use an https:// URL for {variant_id}",
            }
        )

    if spec.get("no_exclamation_in_headline"):
        all_headlines = [headline] + list(headlines or [])
        if any("!" in (h or "") for h in all_headlines):
            findings.append(
                {
                    "severity": "blocker",
                    "category": "editorial",
                    "variant_id": variant_id,
                    "field": "headline",
                    "message": f"{variant_id}: Google Search headlines must not contain exclamation marks ('!')",
                    "suggestion": f"Remove '!' from Google Search headlines of {variant_id}",
                }
            )

    blob = " ".join(part for part in (hook, headline, primary_text, description) if part)
    if _EXCESSIVE_PUNCT_RE.search(blob):
        findings.append(
            {
                "severity": "warning",
                "category": "editorial",
                "variant_id": variant_id,
                "field": "primary_text",
                "message": f"{variant_id}: excessive punctuation ('!!!' / '???') reduces ad quality",
                "suggestion": f"Replace repeated punctuation with single punctuation in {variant_id}",
            }
        )

    caps_words = _ALL_CAPS_WORD_RE.findall(blob)
    if len(caps_words) >= 4:
        findings.append(
            {
                "severity": "warning",
                "category": "editorial",
                "variant_id": variant_id,
                "field": "primary_text",
                "message": f"{variant_id}: excessive ALL-CAPS words ({len(caps_words)}) may trigger ad rejection",
                "suggestion": f"Use natural sentence casing in {variant_id}",
            }
        )

    fold_limit = spec.get("fold_limit")
    if fold_limit and len(primary_text or "") > fold_limit:
        findings.append(
            {
                "severity": "info",
                "category": "readability",
                "variant_id": variant_id,
                "field": "primary_text",
                "message": (
                    f"{variant_id}: primary_text exceeds Meta Feed fold ({len(primary_text)} > {fold_limit} chars)"
                ),
                "suggestion": f"Front-load key value proposition within first {fold_limit} chars of {variant_id}",
            }
        )

    return findings
