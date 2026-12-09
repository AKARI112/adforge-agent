"""Critic agent: deterministic compliance, character limits, rubric scoring, and safe auto-revision."""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from agents.compliance import (
    BANNED_CLAIMS,
    LIMITS,
    PLATFORM_SPECS,
    check_editorial_issues,
    contains_phrase,
    scrub_prohibited,
    smart_truncate,
)
from models.schemas import AdVariant, BrandKit, CriticIssue, CriticReport, ProductBrief

__all__ = ["LIMITS", "BANNED_CLAIMS", "audit_variants", "revise_variants"]

_EXCESSIVE_PUNCT_RE = re.compile(r"([!?]){2,}")
_UNSAFE_URL_RE = re.compile(r"^\s*(?:javascript|data|vbscript|file):", re.IGNORECASE)


class _LLMVariantRewrite(BaseModel):
    hook: str = ""
    headline: str = ""
    primary_text: str = ""
    description: str = ""
    cta: str = ""
    headlines: list[str] = Field(default_factory=list)
    descriptions: list[str] = Field(default_factory=list)


def _all_banned_phrases(brand: BrandKit | None) -> list[str]:
    extra = list(brand.forbidden_claims) if brand and brand.forbidden_claims else []
    seen: set[str] = set()
    merged: list[str] = []
    for phrase in BANNED_CLAIMS + extra:
        cleaned = str(phrase or "").strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            merged.append(cleaned)
    return merged


def _as_variant(item: AdVariant | dict[str, Any]) -> AdVariant:
    if isinstance(item, AdVariant):
        return item
    return AdVariant(**item)


def audit_variants(
    variants: list[AdVariant],
    brand: BrandKit | None = None,
    threshold: int = 85,
) -> CriticReport:
    """Audit variants against platform limits, prohibited claims, and editorial rules."""
    flags: list[str] = []
    violations: list[str] = []
    instructions: list[str] = []
    issues: list[CriticIssue] = []
    variant_scores: dict[str, int] = {}

    banned = _all_banned_phrases(brand)

    policy_penalties = 0
    limit_penalties = 0
    cta_penalties = 0
    editorial_penalties = 0

    for raw_v in variants:
        v = _as_variant(raw_v)
        v_score = 100
        spec = PLATFORM_SPECS.get(v.platform, {})
        limits = spec.get("limits", LIMITS.get(v.platform, {}))

        # 1. Primary field character limits
        for field, limit in limits.items():
            value = getattr(v, field, "") or ""
            if len(value) > limit:
                msg = f"{v.variant_id}: {field} is {len(value)} chars (limit {limit})"
                sugg = f"Shorten {field} of {v.variant_id} to <= {limit} chars"
                violations.append(msg)
                instructions.append(sugg)
                issues.append(
                    CriticIssue(
                        severity="blocker",
                        category="char_limit",
                        variant_id=v.variant_id,
                        field=field,
                        message=msg,
                        suggestion=sugg,
                    )
                )
                v_score -= 10
                limit_penalties += 1

        # 2. RSA / multi-headline & description array limits
        hl_limit = limits.get("headline", 30)
        for idx, hl in enumerate(v.headlines or []):
            if len(hl) > hl_limit:
                msg = f"{v.variant_id}: headlines[{idx}] is {len(hl)} chars (limit {hl_limit})"
                sugg = f"Shorten headlines[{idx}] of {v.variant_id} to <= {hl_limit} chars"
                violations.append(msg)
                instructions.append(sugg)
                issues.append(
                    CriticIssue(
                        severity="blocker",
                        category="char_limit",
                        variant_id=v.variant_id,
                        field=f"headlines[{idx}]",
                        message=msg,
                        suggestion=sugg,
                    )
                )
                v_score -= 6
                limit_penalties += 1

        desc_limit = limits.get("description", 90)
        for idx, desc in enumerate(v.descriptions or []):
            if len(desc) > desc_limit:
                msg = f"{v.variant_id}: descriptions[{idx}] is {len(desc)} chars (limit {desc_limit})"
                sugg = f"Shorten descriptions[{idx}] of {v.variant_id} to <= {desc_limit} chars"
                violations.append(msg)
                instructions.append(sugg)
                issues.append(
                    CriticIssue(
                        severity="blocker",
                        category="char_limit",
                        variant_id=v.variant_id,
                        field=f"descriptions[{idx}]",
                        message=msg,
                        suggestion=sugg,
                    )
                )
                v_score -= 6
                limit_penalties += 1

        path_limit = int(spec.get("display_path_limit", 15))
        for idx, p in enumerate(v.display_paths or []):
            if len(p) > path_limit:
                msg = f"{v.variant_id}: display_paths[{idx}] is {len(p)} chars (limit {path_limit})"
                sugg = f"Shorten display_paths[{idx}] of {v.variant_id} to <= {path_limit} chars"
                violations.append(msg)
                instructions.append(sugg)
                issues.append(
                    CriticIssue(
                        severity="blocker",
                        category="char_limit",
                        variant_id=v.variant_id,
                        field=f"display_paths[{idx}]",
                        message=msg,
                        suggestion=sugg,
                    )
                )
                v_score -= 4
                limit_penalties += 1

        # 3. Prohibited claims (EN + AR normalized, Unicode word-boundary aware)
        text_fields: list[tuple[str, str]] = [
            ("hook", v.hook or ""),
            ("headline", v.headline or ""),
            ("primary_text", v.primary_text or ""),
            ("description", v.description or ""),
            ("cta", v.cta or ""),
        ]
        for idx, hl in enumerate(v.headlines or []):
            text_fields.append((f"headlines[{idx}]", hl or ""))
        for idx, desc in enumerate(v.descriptions or []):
            text_fields.append((f"descriptions[{idx}]", desc or ""))

        matched_claims_for_variant: set[str] = set()
        for field_name, field_value in text_fields:
            if not field_value:
                continue
            for claim in banned:
                if claim in matched_claims_for_variant:
                    continue
                if contains_phrase(field_value, claim):
                    matched_claims_for_variant.add(claim)
                    msg = f"{v.variant_id}: prohibited claim {claim!r} in {field_name}"
                    sugg = f"Remove prohibited claim {claim!r} from {v.variant_id}"
                    flags.append(msg)
                    instructions.append(sugg)
                    issues.append(
                        CriticIssue(
                            severity="blocker",
                            category="policy",
                            variant_id=v.variant_id,
                            field=field_name,
                            message=msg,
                            suggestion=sugg,
                        )
                    )
                    v_score -= 15
                    policy_penalties += 1

        # 4. CTA presence check
        if not (v.cta or "").strip():
            msg = f"{v.variant_id}: missing CTA"
            sugg = f"Add a CTA to {v.variant_id}"
            flags.append(msg)
            instructions.append(sugg)
            issues.append(
                CriticIssue(
                    severity="blocker",
                    category="cta",
                    variant_id=v.variant_id,
                    field="cta",
                    message=msg,
                    suggestion=sugg,
                )
            )
            v_score -= 12
            cta_penalties += 1

        # 5. Editorial & platform-specific rules
        editorial_findings = check_editorial_issues(
            variant_id=v.variant_id,
            platform=v.platform,
            hook=v.hook,
            headline=v.headline,
            primary_text=v.primary_text,
            description=v.description,
            headlines=v.headlines,
            utm_url=v.utm_url,
        )
        for finding in editorial_findings:
            issue = CriticIssue(**finding)
            issues.append(issue)
            if issue.severity == "blocker":
                flags.append(issue.message)
                instructions.append(issue.suggestion)
                v_score -= 12
                editorial_penalties += 1
            elif issue.severity == "warning":
                instructions.append(issue.suggestion)
                v_score -= 4
                editorial_penalties += 1

        variant_scores[v.variant_id] = max(0, min(100, v_score))

    blockers_count = sum(1 for issue in issues if issue.severity == "blocker")
    warnings_count = sum(1 for issue in issues if issue.severity == "warning")

    if not variants:
        score = 100
    else:
        penalty_score = max(0, 100 - 8 * len(violations) - 12 * len(flags) - 3 * warnings_count)
        avg_variant_score = round(sum(variant_scores.values()) / len(variant_scores))
        score = min(penalty_score, avg_variant_score)

    rubric = {
        "policy_compliance": max(0, 100 - 20 * policy_penalties),
        "char_limits": max(0, 100 - 12 * limit_penalties),
        "cta_presence": max(0, 100 - 25 * cta_penalties),
        "editorial_quality": max(0, 100 - 10 * editorial_penalties),
    }

    # Zero-blocker hard gate: any blocker fails audit regardless of numeric score.
    passed = score >= threshold and blockers_count == 0

    return CriticReport(
        score=score,
        passed=passed,
        policy_flags=flags,
        char_limit_violations=violations,
        revision_instructions=sorted(set(instructions)),
        issues=issues,
        variant_scores=variant_scores,
        rubric=rubric,
        blockers_count=blockers_count,
    )


def _safe_fallback_field(
    field: str,
    lang: str,
    product: ProductBrief | None,
    brand: BrandKit | None,
    banned: list[str],
    limit: int | None = None,
) -> str:
    raw_name = (product.product_name if product else "") or ("منتجك" if lang == "ar" else "your product")
    raw_brand = (brand.brand_name if brand else "") or ("متجرك" if lang == "ar" else "your store")
    name = scrub_prohibited(raw_name, banned) or ("المنتج" if lang == "ar" else "this product")
    brand_name = scrub_prohibited(raw_brand, banned) or ("المتجر" if lang == "ar" else "our store")

    if lang == "ar":
        defaults = {
            "hook": f"اكتشف {name} اليوم",
            "headline": f"جرّب {name}",
            "primary_text": f"اكتشف {name} من {brand_name} بتجربة يومية موثوقة وجودة عالية.",
            "description": f"تسوق {name} الآن مع شحن سريع.",
            "cta": "اطلب الآن",
        }
    else:
        defaults = {
            "hook": f"Discover {name} today",
            "headline": f"Discover {name}",
            "primary_text": f"Experience {name} from {brand_name}, crafted for everyday quality.",
            "description": f"Shop {name} today with fast delivery.",
            "cta": "Shop Now",
        }
    text = scrub_prohibited(defaults.get(field, defaults["headline"]), banned)
    if not text:
        text = "اطلب الآن" if lang == "ar" else "Discover more"
    if limit is not None:
        text = smart_truncate(text, limit)
    return text


def _clean_editorial(text: str, *, platform: str, is_headline: bool) -> str:
    if not text:
        return ""
    cleaned = _EXCESSIVE_PUNCT_RE.sub(lambda m: m.group(1), text)
    if is_headline and PLATFORM_SPECS.get(platform, {}).get("no_exclamation_in_headline"):
        cleaned = cleaned.replace("!", "")
    # Soften ALL-CAPS runs (>= 4 caps words) without breaking acronyms/brand abbreviations
    caps_words = re.findall(r"\b[A-Z]{4,}\b", cleaned)
    if len(caps_words) >= 4:
        cleaned = re.sub(
            r"\b[A-Z]{4,}\b",
            lambda m: m.group(0).capitalize(),
            cleaned,
        )
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _llm_rewrite_variant(
    variant: AdVariant,
    brand: BrandKit | None,
    product: ProductBrief | None,
    issues_for_variant: list[CriticIssue],
    llm: Any,
) -> AdVariant:
    """Optionally use a live LLM to rewrite flagged copy cleanly."""
    if llm is None or getattr(llm, "name", "mock") == "mock":
        return variant
    if not hasattr(llm, "complete_structured"):
        return variant
    limits = LIMITS.get(variant.platform, {})
    issue_lines = "\n".join(f"- [{i.severity}] {i.field}: {i.message} ({i.suggestion})" for i in issues_for_variant)
    prompt = (
        f"Rewrite this {variant.platform} ad variant in language='{variant.language}' to fix all compliance issues.\n"
        f"Brand: {brand.brand_name if brand else 'Store'} | Tone: {brand.tone if brand else 'confident'}\n"
        f"Product: {product.product_name if product else 'Product'}\n"
        f"Character limits: {limits}\n"
        f"Issues to fix:\n{issue_lines}\n"
        f"Current copy: hook={variant.hook!r}, headline={variant.headline!r}, "
        f"primary_text={variant.primary_text!r}, description={variant.description!r}, cta={variant.cta!r}."
    )
    try:
        rewritten, _usage = llm.complete_structured(
            prompt,
            _LLMVariantRewrite,
            system="You are an ad policy compliance editor. Return compliant, natural copy.",
            fallback_fn=lambda: _LLMVariantRewrite(
                hook=variant.hook,
                headline=variant.headline,
                primary_text=variant.primary_text,
                description=variant.description,
                cta=variant.cta,
                headlines=list(variant.headlines),
                descriptions=list(variant.descriptions),
            ),
            max_repair_attempts=1,
        )
        data = variant.model_dump()
        for field in ("hook", "headline", "primary_text", "description", "cta"):
            val = getattr(rewritten, field, "")
            if val and val.strip():
                data[field] = val.strip()
        if rewritten.headlines:
            data["headlines"] = [h.strip() for h in rewritten.headlines if h.strip()]
        if rewritten.descriptions:
            data["descriptions"] = [d.strip() for d in rewritten.descriptions if d.strip()]
        return AdVariant(**data)
    except Exception:
        return variant


def revise_variants(
    variants: list[AdVariant],
    brand: BrandKit | None = None,
    *,
    report: CriticReport | None = None,
    product: ProductBrief | None = None,
    llm: Any = None,
) -> list[AdVariant]:
    """Auto-revise variants: optional LLM rewrite + deterministic compliance scrub & truncation.

    Guarantees banned claims are NEVER restored via fallback slicing.
    """
    banned = _all_banned_phrases(brand)
    issues_by_variant: dict[str, list[CriticIssue]] = {}
    if report is not None:
        for issue in report.issues:
            issues_by_variant.setdefault(issue.variant_id, []).append(issue)

    revised: list[AdVariant] = []
    for raw_v in variants:
        v = _as_variant(raw_v)
        v_issues = issues_by_variant.get(v.variant_id, [])
        if llm is not None and v_issues:
            v = _llm_rewrite_variant(v, brand, product, v_issues, llm)

        data = v.model_dump()
        spec = PLATFORM_SPECS.get(v.platform, {})
        limits = spec.get("limits", LIMITS.get(v.platform, {}))
        lang = v.language

        # 1. Scrub prohibited claims & clean editorial issues on all primary text fields
        for field in ("hook", "headline", "primary_text", "description"):
            original = data.get(field) or ""
            cleaned = scrub_prohibited(original, banned)
            cleaned = _clean_editorial(cleaned, platform=v.platform, is_headline=(field == "headline"))
            limit = limits.get(field)
            if not cleaned and (original.strip() or field in ("headline", "description", "primary_text")):
                cleaned = _safe_fallback_field(field, lang, product, brand, banned, limit=limit)
            if limit is not None:
                cleaned = smart_truncate(cleaned, limit)
            data[field] = cleaned

        # 2. Scrub & enforce limits on RSA headlines / descriptions / display_paths
        hl_limit = limits.get("headline", 30)
        if data.get("headlines"):
            clean_hls: list[str] = []
            for hl in data["headlines"]:
                c = scrub_prohibited(str(hl or ""), banned)
                c = _clean_editorial(c, platform=v.platform, is_headline=True)
                c = smart_truncate(c, hl_limit)
                if c:
                    clean_hls.append(c)
            if not clean_hls:
                clean_hls = [_safe_fallback_field("headline", lang, product, brand, banned, limit=hl_limit)]
            data["headlines"] = clean_hls

        desc_limit = limits.get("description", 90)
        if data.get("descriptions"):
            clean_descs: list[str] = []
            for d in data["descriptions"]:
                c = scrub_prohibited(str(d or ""), banned)
                c = _clean_editorial(c, platform=v.platform, is_headline=False)
                c = smart_truncate(c, desc_limit)
                if c:
                    clean_descs.append(c)
            if not clean_descs:
                clean_descs = [_safe_fallback_field("description", lang, product, brand, banned, limit=desc_limit)]
            data["descriptions"] = clean_descs

        path_limit = int(spec.get("display_path_limit", 15))
        if data.get("display_paths"):
            data["display_paths"] = [
                smart_truncate(scrub_prohibited(str(p or ""), banned), path_limit)
                for p in data["display_paths"]
                if str(p or "").strip()
            ]

        # 3. Clean CTA
        cta_cleaned = scrub_prohibited(data.get("cta") or "", banned)
        cta_cleaned = _clean_editorial(cta_cleaned, platform=v.platform, is_headline=False)
        if not cta_cleaned.strip():
            cta_cleaned = "اطلب الآن" if lang == "ar" else "Shop Now"
        data["cta"] = cta_cleaned

        # 4. Sanitize unsafe utm_url
        if _UNSAFE_URL_RE.match(data.get("utm_url") or ""):
            data["utm_url"] = product.landing_page_url if product else "https://example.com/product"

        revised.append(AdVariant(**data))
    return revised
