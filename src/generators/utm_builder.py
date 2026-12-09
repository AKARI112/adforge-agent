"""Standardized UTM tracking link builder."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


def slugify(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", (value or "").strip().lower())
    return value.strip("-") or "campaign"


def build_utm_url(base_url: str, source: str, medium: str = "paid_social",
                  campaign: str = "campaign", content: str = "") -> str:
    base = base_url or "https://example.com/"
    if "://" not in base:
        base = "https://" + base
    parts = urlparse(base)
    query = dict(parse_qsl(parts.query))
    query.update({
        "utm_source": slugify(source),
        "utm_medium": slugify(medium),
        "utm_campaign": slugify(campaign),
    })
    if content:
        query["utm_content"] = slugify(content)
    return urlunparse(parts._replace(query=urlencode(query)))
