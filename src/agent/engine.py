"""Tool-calling agent loop: Plan -> Execute Tools -> Self-Critique (+ Auto-Revise) -> Final.

Every run returns a structured, JSON-serialisable dict including the plan,
per-step tool execution logs, analysis, bilingual campaign, critique and
final output, so the CLI, web dashboard and MCP server share one contract.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.llm import get_llm_provider
from agents.compliance import BANNED_CLAIMS, contains_phrase, scrub_prohibited
from config import Settings
from tools.brand_memory import BrandMemory, BrandProfile
from tools.campaign_generator import generate_campaign
from tools.export_bundle import export_bundle
from tools.product_analyzer import analyze_product


def _scrub_campaign_tree(obj: Any, phrases: list[str]) -> Any:
    if isinstance(obj, str):
        return scrub_prohibited(obj, phrases)
    if isinstance(obj, list):
        return [_scrub_campaign_tree(item, phrases) for item in obj]
    if isinstance(obj, dict):
        return {k: _scrub_campaign_tree(v, phrases) for k, v in obj.items()}
    return obj


class AdForgeAgent:
    def __init__(
        self,
        settings: Settings | None = None,
        brand_memory: BrandMemory | None = None,
        llm: Any = None,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self.brand_memory = brand_memory or BrandMemory(self.settings.db_path)
        self.llm = llm or get_llm_provider(self.settings)

    # -- loop phases -----------------------------------------------------
    def _plan(self, product_name: str, brand_name: str | None, export: bool) -> list[dict[str, Any]]:
        steps = [
            {"step": 1, "tool": "brand_memory", "action": f"Load brand profile for {brand_name or 'default brand'}"},
            {
                "step": 2,
                "tool": "product_analyzer",
                "action": f"Analyze positioning, USP, pricing and pain points for {product_name}",
            },
            {
                "step": 3,
                "tool": "campaign_generator",
                "action": "Generate bilingual (AR/EN) SEO copy, Meta/TikTok ads and video scripts",
            },
            {
                "step": 4,
                "tool": "self_critique",
                "action": "Check bilingual completeness, policy compliance, forbidden words and asset coverage",
            },
        ]
        if export:
            steps.append(
                {"step": 5, "tool": "export_bundle", "action": "Export Markdown + JSON bundle to outputs/"}
            )
        return steps

    def _critique(self, campaign: dict[str, Any], brand: BrandProfile) -> dict[str, Any]:
        issues: list[str] = []
        seo = campaign.get("seo", {})
        if not seo.get("description_en"):
            issues.append("Missing English SEO description")
        if not seo.get("description_ar"):
            issues.append("Missing Arabic SEO description")
        if len(campaign.get("ads", [])) < 2:
            issues.append("Fewer than two ad variations generated")
        if not campaign.get("video_scripts"):
            issues.append("No video scripts generated")

        blob = json.dumps(campaign, ensure_ascii=False)
        checked_phrases = list(BANNED_CLAIMS) + list(brand.forbidden_words or [])
        seen: set[str] = set()
        for word in checked_phrases:
            w = str(word or "").strip()
            if w and w.lower() not in seen and contains_phrase(blob, w):
                seen.add(w.lower())
                issues.append(f"Forbidden word or prohibited claim present in output: {w}")

        score = max(0, 100 - 20 * len(issues))
        return {"score": score, "passed": not issues, "issues": issues}

    def _safe_llm_summary(self, product_name: str, brand: BrandProfile) -> tuple[str, dict[str, Any]]:
        prompt = (
            f"Summarise the bilingual campaign angle for '{product_name}' "
            f"by '{brand.brand_name}' (tone: {brand.tone}) in one concise sentence."
        )
        system = "You are AdForge, an e-commerce marketing agent."
        try:
            if hasattr(self.llm, "complete_with_meta"):
                resp = self.llm.complete_with_meta(prompt, system=system)
                usage = resp.usage.to_dict() if hasattr(resp.usage, "to_dict") else {}
                return resp.text, usage
            return self.llm.complete(prompt, system=system), {}
        except Exception as exc:
            fallback_note = (
                f"Campaign strategy for {product_name} by {brand.brand_name} "
                f"(fallback summary; provider error: {type(exc).__name__})."
            )
            return fallback_note, {"fallback_used": True, "warning": str(exc)}

    # -- main entry point -------------------------------------------------
    def run(
        self,
        product_name: str,
        description: str = "",
        brand_name: str | None = None,
        brand_profile: dict[str, Any] | None = None,
        price: float | None = None,
        features: list[str] | None = None,
        export: bool = False,
        output_dir: str | Path | None = None,
        currency: str = "USD",
    ) -> dict[str, Any]:
        if not product_name or not product_name.strip():
            raise ValueError("product_name is required")
        logs: list[dict[str, Any]] = []

        def log(step: int, tool: str, status: str, detail: str) -> None:
            logs.append({"step": step, "tool": tool, "status": status, "detail": detail})

        plan = self._plan(product_name, brand_name, export)

        # 1. brand_memory
        if brand_profile:
            brand = self.brand_memory.save(BrandProfile.from_dict(brand_profile))
            log(1, "brand_memory", "ok", f"Saved brand profile '{brand.brand_name}'")
        elif brand_name and (found := self.brand_memory.get(brand_name)):
            brand = found
            log(1, "brand_memory", "ok", f"Loaded brand profile '{brand.brand_name}'")
        else:
            brand = BrandProfile(brand_name=brand_name or "Your Brand")
            log(1, "brand_memory", "ok", f"No saved profile; using defaults for '{brand.brand_name}'")

        # 2. product_analyzer
        analysis = analyze_product(
            product_name,
            description=description,
            price=price,
            features=features,
            target_audience=brand.target_audience,
            currency=currency,
        )
        log(2, "product_analyzer", "ok", f"Category={analysis['category']}; {len(analysis['usp'])} USPs")

        # 3. campaign_generator (+ LLM summary note with safe error fallback)
        campaign = generate_campaign(analysis, brand)
        llm_note, llm_usage = self._safe_llm_summary(product_name, brand)
        log(
            3,
            "campaign_generator",
            "ok",
            f"{len(campaign['ads'])} ads, {len(campaign['video_scripts'])} "
            f"video scripts (provider={getattr(self.llm, 'name', 'mock')})",
        )

        # 4. self-critique + 1-pass auto-revision on compliance issues
        critique = self._critique(campaign, brand)
        revised_once = False
        if not critique["passed"]:
            phrases = list(BANNED_CLAIMS) + list(brand.forbidden_words or [])
            campaign = _scrub_campaign_tree(campaign, phrases)
            revised_once = True
            critique = self._critique(campaign, brand)

        log(
            4,
            "self_critique",
            "ok" if critique["passed"] else "warning",
            f"Score {critique['score']}/100"
            f"{' (auto-revised)' if revised_once else ''}; issues={critique['issues']}",
        )

        result: dict[str, Any] = {
            "product_name": product_name,
            "brand": brand.to_dict(),
            "provider": getattr(self.llm, "name", "mock"),
            "plan": plan,
            "logs": logs,
            "analysis": analysis,
            "campaign": campaign,
            "critique": critique,
            "telemetry": llm_usage,
            "final": {
                "summary": llm_note,
                "headline_en": campaign["seo"]["title_en"],
                "headline_ar": campaign["seo"]["title_ar"],
                "ready_to_publish": critique["passed"],
            },
            "export": None,
        }

        # 5. export_bundle (optional)
        if export:
            result["export"] = export_bundle(
                {"analysis": analysis, "campaign": campaign},
                output_dir or self.settings.outputs_path,
            )
            log(
                5,
                "export_bundle",
                "ok",
                f"Wrote {result['export']['markdown_path']} and {result['export']['json_path']}",
            )

        return result
