"""Tool-calling agent loop: Plan -> Execute Tools -> Self-Critique -> Final.

Every run returns a structured, JSON-serialisable dict including the plan,
per-step tool execution logs, analysis, bilingual campaign, critique and
final output, so the CLI, web dashboard and MCP server share one contract.
"""
from __future__ import annotations

import json
from pathlib import Path

from agent.llm import get_llm_provider
from config import Settings
from tools.brand_memory import BrandMemory, BrandProfile
from tools.campaign_generator import generate_campaign
from tools.export_bundle import export_bundle
from tools.product_analyzer import analyze_product


class CommercePulseAgent:
    def __init__(
        self,
        settings: Settings | None = None,
        brand_memory: BrandMemory | None = None,
        llm=None,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self.brand_memory = brand_memory or BrandMemory(self.settings.db_path)
        self.llm = llm or get_llm_provider(self.settings)

    # -- loop phases -----------------------------------------------------
    def _plan(self, product_name: str, brand_name: str | None, export: bool) -> list[dict]:
        steps = [
            {"step": 1, "tool": "brand_memory", "action": f"Load brand profile for {brand_name or 'default brand'}"},
            {"step": 2, "tool": "product_analyzer", "action": f"Analyze positioning, USP, pricing and pain points for {product_name}"},
            {"step": 3, "tool": "campaign_generator", "action": "Generate bilingual (AR/EN) SEO copy, Meta/TikTok ads and video scripts"},
            {"step": 4, "tool": "self_critique", "action": "Check bilingual completeness, forbidden words and asset coverage"},
        ]
        if export:
            steps.append(
                {"step": 5, "tool": "export_bundle", "action": "Export Markdown + JSON bundle to outputs/"}
            )
        return steps

    def _critique(self, campaign: dict, brand: BrandProfile) -> dict:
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
        for word in brand.forbidden_words:
            if word and word in blob:
                issues.append(f"Forbidden word present in output: {word}")
        score = max(0, 100 - 20 * len(issues))
        return {"score": score, "passed": not issues, "issues": issues}

    # -- main entry point -------------------------------------------------
    def run(
        self,
        product_name: str,
        description: str = "",
        brand_name: str | None = None,
        brand_profile: dict | None = None,
        price: float | None = None,
        features: list[str] | None = None,
        export: bool = False,
        output_dir: str | Path | None = None,
    ) -> dict:
        if not product_name.strip():
            raise ValueError("product_name is required")
        logs: list[dict] = []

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
        )
        log(2, "product_analyzer", "ok", f"Category={analysis['category']}; {len(analysis['usp'])} USPs")

        # 3. campaign_generator (+ LLM summary note from the configured provider)
        campaign = generate_campaign(analysis, brand)
        llm_note = self.llm.complete(
            f"Summarise the campaign angle for {product_name} in one sentence.",
            system="You are CommercePulse AI, an e-commerce marketing agent.",
        )
        log(3, "campaign_generator", "ok",
            f"{len(campaign['ads'])} ads, {len(campaign['video_scripts'])} "
            f"video scripts (provider={self.llm.name})")

        # 4. self-critique
        critique = self._critique(campaign, brand)
        log(4, "self_critique", "ok" if critique["passed"] else "warning",
            f"Score {critique['score']}/100; issues={critique['issues']}")

        result: dict = {
            "product_name": product_name,
            "brand": brand.to_dict(),
            "provider": self.llm.name,
            "plan": plan,
            "logs": logs,
            "analysis": analysis,
            "campaign": campaign,
            "critique": critique,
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
            log(5, "export_bundle", "ok", f"Wrote {result['export']['markdown_path']} and {result['export']['json_path']}")

        return result
