"""Hardened, Unicode/Arabic-safe UTM tracking link builder."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from models.schemas import _validate_http_url

_ARABIC_TRANSLIT: dict[str, str] = {
    "ا": "a",
    "أ": "a",
    "إ": "i",
    "آ": "aa",
    "ٱ": "a",
    "ب": "b",
    "ت": "t",
    "ث": "th",
    "ج": "j",
    "ح": "h",
    "خ": "kh",
    "د": "d",
    "ذ": "dh",
    "ر": "r",
    "ز": "z",
    "س": "s",
    "ش": "sh",
    "ص": "s",
    "ض": "d",
    "ط": "t",
    "ظ": "z",
    "ع": "a",
    "غ": "gh",
    "ف": "f",
    "ق": "q",
    "ك": "k",
    "ل": "l",
    "م": "m",
    "ن": "n",
    "ه": "h",
    "ة": "h",
    "و": "w",
    "ؤ": "w",
    "ي": "y",
    "ى": "a",
    "ئ": "y",
    "ء": "",
    "٠": "0",
    "١": "1",
    "٢": "2",
    "٣": "3",
    "٤": "4",
    "٥": "5",
    "٦": "6",
    "٧": "7",
    "٨": "8",
    "٩": "9",
    "۰": "0",
    "۱": "1",
    "۲": "2",
    "۳": "3",
    "۴": "4",
    "۵": "5",
    "۶": "6",
    "۷": "7",
    "۸": "8",
    "۹": "9",
}
_ARABIC_DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def _transliterate_to_ascii(text: str) -> str:
    cleaned = _ARABIC_DIACRITICS_RE.sub("", text)
    mapped = "".join(_ARABIC_TRANSLIT.get(ch, ch) for ch in cleaned)
    decomposed = unicodedata.normalize("NFKD", mapped)
    return decomposed.encode("ascii", "ignore").decode("ascii")


def slugify(value: str, *, max_length: int = 64) -> str:
    """Create a deterministic, URL/filename-safe ASCII slug supporting Arabic and Unicode.

    Pure ASCII strings preserve readable hyphenated slugs (e.g. ``'Glow Serum' -> 'glow-serum'``).
    Non-ASCII / Arabic strings are transliterated and suffixed with a deterministic short hash
    so distinct Arabic strings never collide on ``'campaign'``.
    """
    raw = (value or "").strip()
    if not raw:
        return "campaign"

    has_non_ascii = any(ord(ch) > 127 for ch in raw)
    ascii_text = _transliterate_to_ascii(raw) if has_non_ascii else raw
    base = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text.lower()).strip("-")

    if has_non_ascii:
        digest = hashlib.sha256(unicodedata.normalize("NFKC", raw).encode("utf-8")).hexdigest()[:6]
        if base:
            trimmed = base[: max(1, max_length - 7)].rstrip("-")
            return f"{trimmed}-{digest}"
        return f"item-{digest}"

    if not base:
        return "campaign"
    return base[:max_length].rstrip("-") or "campaign"


def _utm_medium_slug(medium: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", (medium or "").strip().lower()).strip("-_")
    return cleaned or "paid_social"


def build_utm_url(
    base_url: str,
    source: str,
    medium: str = "paid_social",
    campaign: str = "launch",
    content: str = "",
    term: str = "",
) -> str:
    """Attach standardized UTM parameters to a strictly validated http(s) URL.

    Rejects unsafe schemes (``javascript:``, ``data:``, ``file:``, etc.) with ``ValueError``
    and preserves duplicate existing query parameters.
    """
    validated_base = _validate_http_url(base_url or "https://example.com/", allow_empty=False)
    parts = urlparse(validated_base)

    existing_pairs = parse_qsl(parts.query, keep_blank_values=True)
    utm_updates: dict[str, str] = {
        "utm_source": slugify(source),
        "utm_medium": _utm_medium_slug(medium),
        "utm_campaign": slugify(campaign),
    }
    if content and content.strip():
        utm_updates["utm_content"] = slugify(content)
    if term and term.strip():
        utm_updates["utm_term"] = re.sub(r"\s+", " ", term.strip())

    # Preserve non-overridden params (including duplicate keys!) in original order.
    filtered_pairs = [(k, v) for (k, v) in existing_pairs if k not in utm_updates]
    for k, v in utm_updates.items():
        filtered_pairs.append((k, v))

    return urlunparse(parts._replace(query=urlencode(filtered_pairs, doseq=True)))
