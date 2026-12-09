"""Programmatic minimalist SVG ad banners (EN + Arabic RTL)."""
from __future__ import annotations

import textwrap
from xml.sax.saxutils import escape

SIZES = {"square": (1080, 1080), "story": (1080, 1920), "landscape": (1200, 628),
         "1:1": (1080, 1080), "9:16": (1080, 1920), "16:9": (1200, 628)}


def _is_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06FF" for ch in text or "")


def render_svg(headline: str, brand_name: str = "(اسم متجرك)", cta: str = "Shop Now",
               offer: str = "", primary_color: str = "#111827",
               secondary_color: str = "#F59E0B", accent_color: str = "#2563EB",
               size: str = "square", subtext: str = "") -> str:
    width, height = SIZES.get(size, SIZES["square"])
    rtl = _is_arabic(headline + brand_name)
    direction = "rtl" if rtl else "ltr"
    anchor = "end" if rtl else "start"
    x = width - 80 if rtl else 80
    lines = textwrap.wrap(headline, width=22)[:4] or [headline]
    font = max(44, width // 16)
    tspans = "".join(
        f'<tspan x="{x}" dy="{0 if i == 0 else int(font * 1.25)}">{escape(line)}</tspan>'
        for i, line in enumerate(lines)
    )
    offer_svg = ""
    if offer:
        offer_svg = (
            f'<rect x="{width - 360 if not rtl else 80}" y="70" width="280" height="72" rx="36" '
            f'fill="{escape(secondary_color)}"/>'
            f'<text x="{width - 220 if not rtl else 220}" y="118" font-size="34" '
            f'font-family="Arial, sans-serif" font-weight="bold" fill="#111827" '
            f'text-anchor="middle">{escape(offer[:24])}</text>'
        )
    cta_x = width - 400 if rtl else 80
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"
 viewBox="0 0 {width} {height}" dir="{direction}" role="img">
<rect width="{width}" height="{height}" fill="{escape(primary_color)}"/>
<circle cx="{width * 0.85:.0f}" cy="{height * 0.2:.0f}" r="{width * 0.28:.0f}" fill="{escape(accent_color)}" opacity="0.35"/>
{offer_svg}
<text x="{x}" y="{height * 0.34:.0f}" font-size="{font}"
 font-family="Arial, sans-serif" font-weight="bold" fill="#FFFFFF" text-anchor="{anchor}">{tspans}</text>
<text x="{x}" y="{height * 0.34 + len(lines) * font * 1.25 + 30:.0f}" font-size="36"
 font-family="Arial, sans-serif" fill="#E5E7EB" text-anchor="{anchor}">{escape(subtext[:80])}</text>
<text x="{x}" y="{height - 190}" font-size="38"
 font-family="Arial, sans-serif" fill="{escape(secondary_color)}" text-anchor="{anchor}">{escape(brand_name[:48])}</text>
<rect x="{cta_x}" y="{height - 150}" width="320" height="84" rx="42" fill="{escape(secondary_color)}"/>
<text x="{cta_x + 160}" y="{height - 96}" font-size="36"
 font-family="Arial, sans-serif" font-weight="bold" fill="#111827" text-anchor="middle">{escape(cta[:24])}</text>
</svg>'''


def render_svg_creatives(headline: str, **kwargs) -> dict[str, str]:
    return {name: render_svg(headline, size=name, **kwargs)
            for name in ("square", "story", "landscape")}
