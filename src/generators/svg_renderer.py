"""Hardened multi-template bilingual (EN + AR RTL) programmatic SVG ad banner renderer."""
from __future__ import annotations

import re
import textwrap
from xml.sax.saxutils import escape

from models.schemas import _check_hex

SIZES: dict[str, tuple[int, int]] = {
    "square": (1080, 1080),
    "story": (1080, 1920),
    "landscape": (1200, 628),
    "1:1": (1080, 1080),
    "9:16": (1080, 1920),
    "16:9": (1200, 628),
}

TEMPLATES: tuple[str, ...] = (
    "bold_gradient",
    "editorial_split",
    "offer_spotlight",
    "minimal_card",
)

_ARABIC_BLOCKS_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)

_FONT_STACK_AR = "'Cairo', 'Tajawal', 'IBM Plex Sans Arabic', 'Noto Sans Arabic', 'Segoe UI', Tahoma, Arial, sans-serif"
_FONT_STACK_EN = "'Inter', 'Plus Jakarta Sans', 'Segoe UI', system-ui, -apple-system, Arial, sans-serif"


def _is_arabic(text: str) -> bool:
    return bool(_ARABIC_BLOCKS_RE.search(text or ""))


def _xml_escape(text: str) -> str:
    """Escape XML text and attribute quotes to prevent SVG/XSS injection."""
    return escape(str(text or ""), {'"': "&quot;", "'": "&apos;"})


def _relative_luminance(hex_color: str) -> float:
    clean = hex_color.lstrip("#")
    r, g, b = (int(clean[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _chan(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _chan(r) + 0.7152 * _chan(g) + 0.0722 * _chan(b)


def _contrast_text_color(bg_hex: str) -> str:
    """Return high-contrast foreground color (#111827 or #FFFFFF) per WCAG luminance."""
    return "#111827" if _relative_luminance(bg_hex) > 0.36 else "#FFFFFF"


def _muted_text_color(bg_hex: str) -> str:
    return "#374151" if _relative_luminance(bg_hex) > 0.36 else "#E5E7EB"


def _render_template_background(
    template: str,
    width: int,
    height: int,
    primary: str,
    secondary: str,
    accent: str,
    rtl: bool,
) -> tuple[str, str]:
    """Return (defs_svg, bg_svg) for the chosen visual template."""
    if template == "editorial_split":
        panel_w = int(width * 0.32)
        panel_x = 0 if rtl else width - panel_w
        bar_x = panel_w if rtl else width - panel_w - 10
        defs = (
            '<defs><linearGradient id="bgGrad" x1="0%" y1="0%" x2="100%" y2="100%">'
            f'<stop offset="0%" stop-color="{primary}"/>'
            f'<stop offset="100%" stop-color="{primary}" stop-opacity="0.92"/>'
            "</linearGradient></defs>"
        )
        bg = (
            f'<rect width="{width}" height="{height}" fill="url(#bgGrad)"/>'
            f'<rect x="{panel_x}" y="0" width="{panel_w}" height="{height}" fill="{accent}" opacity="0.22"/>'
            f'<rect x="{bar_x}" y="0" width="10" height="{height}" fill="{secondary}" opacity="0.9"/>'
        )
        return defs, bg

    if template == "offer_spotlight":
        pad = 36
        defs = (
            '<defs><radialGradient id="spotGrad" cx="50%" cy="28%" r="72%">'
            f'<stop offset="0%" stop-color="{accent}" stop-opacity="0.45"/>'
            f'<stop offset="100%" stop-color="{primary}" stop-opacity="1"/>'
            "</radialGradient></defs>"
        )
        bg = (
            f'<rect width="{width}" height="{height}" fill="{primary}"/>'
            f'<rect width="{width}" height="{height}" fill="url(#spotGrad)"/>'
            f'<rect x="{pad}" y="{pad}" width="{width - pad * 2}" height="{height - pad * 2}" '
            f'rx="28" fill="none" stroke="{secondary}" stroke-width="4" opacity="0.85"/>'
        )
        return defs, bg

    if template == "minimal_card":
        pad = 44
        defs = ""
        bg = (
            f'<rect width="{width}" height="{height}" fill="{primary}"/>'
            f'<rect x="{pad}" y="{pad}" width="{width - pad * 2}" height="{height - pad * 2}" '
            f'rx="24" fill="{accent}" fill-opacity="0.10" stroke="{secondary}" stroke-opacity="0.45" stroke-width="2"/>'
        )
        return defs, bg

    # Default: bold_gradient
    cx = int(width * (0.16 if rtl else 0.84))
    cy = int(height * 0.22)
    r = int(min(width, height) * 0.34)
    defs = (
        '<defs><linearGradient id="bgGrad" x1="0%" y1="0%" x2="100%" y2="100%">'
        f'<stop offset="0%" stop-color="{primary}"/>'
        f'<stop offset="100%" stop-color="{accent}" stop-opacity="0.88"/>'
        "</linearGradient></defs>"
    )
    bg = (
        f'<rect width="{width}" height="{height}" fill="url(#bgGrad)"/>'
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{secondary}" opacity="0.18"/>'
        f'<circle cx="{width - cx}" cy="{int(height * 0.86)}" r="{int(r * 0.72)}" fill="{accent}" opacity="0.24"/>'
    )
    return defs, bg


def _safe_zone_svg(width: int, height: int) -> str:
    top_h = int(height * 0.14)
    bot_h = int(height * 0.22)
    bot_y = height - bot_h
    return (
        '<g id="safe-zone-guides" opacity="0.55">'
        f'<rect x="0" y="0" width="{width}" height="{top_h}" fill="#EF4444" fill-opacity="0.14"/>'
        f'<line x1="0" y1="{top_h}" x2="{width}" y2="{top_h}" stroke="#F87171" stroke-width="3" stroke-dasharray="14,10"/>'
        f'<rect x="0" y="{bot_y}" width="{width}" height="{bot_h}" fill="#EF4444" fill-opacity="0.14"/>'
        f'<line x1="0" y1="{bot_y}" x2="{width}" y2="{bot_y}" stroke="#F87171" stroke-width="3" stroke-dasharray="14,10"/>'
        "</g>"
    )


def render_svg(
    headline: str,
    brand_name: str = "(اسم متجرك)",
    cta: str = "Shop Now",
    offer: str = "",
    primary_color: str = "#0F172A",
    secondary_color: str = "#F59E0B",
    accent_color: str = "#38BDF8",
    size: str = "square",
    subtext: str = "",
    template: str = "bold_gradient",
    show_safe_zone: bool = False,
) -> str:
    """Render a secure, accessible, non-overlapping bilingual SVG ad banner."""
    # Strict hex validation prevents attribute breakout / CSS injection.
    primary = _check_hex(primary_color)
    secondary = _check_hex(secondary_color)
    accent = _check_hex(accent_color)

    if size not in SIZES:
        size = "square"
    width, height = SIZES[size]
    tpl = template if template in TEMPLATES else "bold_gradient"

    rtl = _is_arabic(f"{headline} {brand_name} {subtext} {offer}")
    direction = "rtl" if rtl else "ltr"
    anchor = "end" if rtl else "start"
    font_family = _FONT_STACK_AR if rtl else _FONT_STACK_EN

    # Auto-localize default English CTA for Arabic creatives
    resolved_cta = (cta or "").strip()
    if rtl and resolved_cta.lower() in ("", "shop now"):
        resolved_cta = "اطلب الآن"
    elif not resolved_cta:
        resolved_cta = "Shop Now"

    fg_main = _contrast_text_color(primary)
    fg_muted = _muted_text_color(primary)
    cta_fg = _contrast_text_color(secondary)

    is_landscape = height < 750
    is_story = height >= 1600
    margin_x = 76 if is_landscape else 84
    x = width - margin_x if rtl else margin_x

    # Dynamic vertical layout regions guaranteed not to overlap on any aspect ratio.
    if is_landscape:
        top_y = 64
        headline_font = 48
        max_hl_lines = 2
        wrap_chars = 28
        sub_font = 26
        brand_font = 28
        cta_h = 64
        cta_w = 270
        cta_y = height - 102
        brand_y = cta_y - 24
        headline_start_y = 196 if offer else 156
    elif is_story:
        top_y = 310 if show_safe_zone else 180
        headline_font = 68
        max_hl_lines = 4
        wrap_chars = 20
        sub_font = 38
        brand_font = 40
        cta_h = 92
        cta_w = 360
        cta_y = height - (470 if show_safe_zone else 240)
        brand_y = cta_y - 54
        headline_start_y = top_y + 200
    else:  # square
        top_y = 76
        headline_font = 62
        max_hl_lines = 3
        wrap_chars = 22
        sub_font = 34
        brand_font = 36
        cta_h = 84
        cta_w = 330
        cta_y = height - 154
        brand_y = cta_y - 44
        headline_start_y = 320

    clean_hl = (headline or "").strip() or (brand_name or "AdForge")
    hl_lines = textwrap.wrap(clean_hl, width=wrap_chars)[:max_hl_lines] or [clean_hl[:wrap_chars]]
    line_step = int(headline_font * 1.24)
    tspans = "".join(
        f'<tspan x="{x}" dy="{0 if i == 0 else line_step}">{_xml_escape(line)}</tspan>'
        for i, line in enumerate(hl_lines)
    )

    headline_bottom_y = headline_start_y + (len(hl_lines) - 1) * line_step
    subtext_y = min(headline_bottom_y + int(headline_font * 0.95), brand_y - 44)

    subtext_svg = ""
    if (subtext or "").strip() and subtext_y < brand_y - 28:
        sub_lines = textwrap.wrap(subtext.strip(), width=46 if is_landscape else 34)[:2]
        sub_step = int(sub_font * 1.32)
        sub_tspans = "".join(
            f'<tspan x="{x}" dy="{0 if i == 0 else sub_step}">{_xml_escape(line)}</tspan>'
            for i, line in enumerate(sub_lines)
        )
        subtext_svg = (
            f'<text x="{x}" y="{subtext_y}" font-size="{sub_font}" '
            f'font-family="{_xml_escape(font_family)}" fill="{fg_muted}" '
            f'text-anchor="{anchor}" unicode-bidi="plaintext">{sub_tspans}</text>'
        )

    offer_svg = ""
    if (offer or "").strip():
        badge_w = 300 if not is_landscape else 270
        badge_h = 66 if not is_landscape else 54
        badge_x = margin_x if rtl else width - margin_x - badge_w
        badge_y = top_y
        badge_font = 30 if not is_landscape else 24
        offer_svg = (
            f'<rect x="{badge_x}" y="{badge_y}" width="{badge_w}" height="{badge_h}" rx="{badge_h // 2}" '
            f'fill="{secondary}"/>'
            f'<text x="{badge_x + badge_w // 2}" y="{badge_y + int(badge_h * 0.66)}" '
            f'font-size="{badge_font}" font-family="{_xml_escape(font_family)}" font-weight="bold" '
            f'fill="{cta_fg}" text-anchor="middle" unicode-bidi="plaintext">{_xml_escape(offer.strip()[:26])}</text>'
        )

    cta_x = width - margin_x - cta_w if rtl else margin_x
    cta_font = 34 if not is_landscape else 26

    defs_svg, bg_svg = _render_template_background(tpl, width, height, primary, secondary, accent, rtl)
    safe_zone_markup = _safe_zone_svg(width, height) if (show_safe_zone and is_story) else ""

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" dir="{direction}" role="img" data-template="{_xml_escape(tpl)}">'
        f"{defs_svg}"
        f"{bg_svg}"
        f"{safe_zone_markup}"
        f"{offer_svg}"
        f'<text x="{x}" y="{headline_start_y}" font-size="{headline_font}" '
        f'font-family="{_xml_escape(font_family)}" font-weight="bold" fill="{fg_main}" '
        f'text-anchor="{anchor}" unicode-bidi="plaintext">{tspans}</text>'
        f"{subtext_svg}"
        f'<text x="{x}" y="{brand_y}" font-size="{brand_font}" '
        f'font-family="{_xml_escape(font_family)}" font-weight="600" fill="{secondary}" '
        f'text-anchor="{anchor}" unicode-bidi="plaintext">{_xml_escape((brand_name or "")[:48])}</text>'
        f'<rect x="{cta_x}" y="{cta_y}" width="{cta_w}" height="{cta_h}" rx="{cta_h // 2}" fill="{secondary}"/>'
        f'<text x="{cta_x + cta_w // 2}" y="{cta_y + int(cta_h * 0.65)}" font-size="{cta_font}" '
        f'font-family="{_xml_escape(font_family)}" font-weight="bold" fill="{cta_fg}" '
        f'text-anchor="middle" unicode-bidi="plaintext">{_xml_escape(resolved_cta[:24])}</text>'
        "</svg>"
    )


def render_svg_creatives(headline: str, **kwargs: object) -> dict[str, str]:
    """Render square, story (9:16), and landscape (16:9) SVGs with consistent styling."""
    return {
        name: render_svg(headline, size=name, **kwargs)  # type: ignore[arg-type]
        for name in ("square", "story", "landscape")
    }
